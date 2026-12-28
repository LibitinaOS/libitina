use std::cell::{RefCell, RefMut};

use smithay::{
    backend::renderer::{
        Renderer,
        element::{
            AsRenderElements, Kind,
            solid::{SolidColorBuffer, SolidColorRenderElement},
        },
    },
    desktop::WindowSurface,
    input::Seat,
    utils::{Logical, Physical, Point, Scale, Serial},
    wayland::shell::xdg::XdgShellHandler,
};

use crate::{dreemurrState, state::Backend};

use super::WindowElement;

pub struct WindowState {
    pub is_ssd: bool,
    pub header_bar: HeaderBar,
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum Control {
    Close,
    Maximize,
    Minimize,
}

impl Control {
    const ALL: [Self; 3] = [Self::Close, Self::Maximize, Self::Minimize];
}

#[derive(Debug, Clone)]
pub struct HeaderBar {
    pointer_loc: Option<Point<f64, Logical>>,
    width: i32,
    background: SolidColorBuffer,
    buttons: [SolidColorBuffer; 3],
    icons: [Vec<(Point<i32, Logical>, SolidColorBuffer)>; 3],
}

pub const HEADER_BAR_HEIGHT: i32 = 32;
const BUTTON_WIDTH: i32 = 32;
const BACKGROUND: [f32; 4] = [0.89, 0.9, 0.92, 1.0];
const BUTTON_HOVER: [f32; 4] = [0.76, 0.78, 0.81, 1.0];
const CLOSE_HOVER: [f32; 4] = [0.91, 0.53, 0.52, 1.0];
const ICON: [f32; 4] = [0.12, 0.14, 0.17, 1.0];

impl Default for HeaderBar {
    fn default() -> Self {
        let stroke = |x, y, w, h| (Point::from((x, y)), SolidColorBuffer::new((w, h), ICON));
        let close = (0..9).flat_map(|i| {
            [stroke(11 + i, 11 + i, 2, 2), stroke(19 - i, 11 + i, 2, 2)]
        }).collect();
        let maximize = vec![
            stroke(11, 11, 10, 1),
            stroke(11, 20, 10, 1),
            stroke(11, 12, 1, 8),
            stroke(20, 12, 1, 8),
        ];
        let minimize = vec![stroke(11, 19, 10, 2)];
        Self {
            pointer_loc: None,
            width: 0,
            background: SolidColorBuffer::default(),
            buttons: std::array::from_fn(|_| SolidColorBuffer::default()),
            icons: [close, maximize, minimize],
        }
    }
}

impl HeaderBar {
    pub fn pointer_enter(&mut self, loc: Point<f64, Logical>) {
        self.pointer_loc = Some(loc);
    }

    pub fn pointer_leave(&mut self) {
        self.pointer_loc = None;
    }

    fn controls(&self) -> impl Iterator<Item = (usize, Control, i32)> {
        Control::ALL.into_iter().enumerate().filter_map(|(index, control)| {
            let x = self.width - BUTTON_WIDTH * (index as i32 + 1);
            (x >= 0).then_some((index, control, x))
        })
    }

    fn control_at_pointer(&self) -> Option<Control> {
        let loc = self.pointer_loc?;
        if !(0.0..f64::from(HEADER_BAR_HEIGHT)).contains(&loc.y) {
            return None;
        }
        self.controls().find_map(|(_, control, x)| {
            (f64::from(x)..f64::from(x + BUTTON_WIDTH)).contains(&loc.x).then_some(control)
        })
    }

    fn run_control<B: Backend>(control: Control, state: &mut dreemurrState<B>, window: &WindowElement) {
        // Button callbacks hold the decoration state. Run geometry changes after it is released.
        let window = window.clone();
        state.handle.insert_idle(move |state| {
            if state.space.element_location(&window).is_none() {
                return;
            }
            if control == Control::Minimize {
                state.minimize_window(&window);
                return;
            }
            match window.0.underlying_surface() {
                WindowSurface::Wayland(surface) => {
                    if control == Control::Close {
                        surface.send_close();
                    } else if surface.with_pending_state(|pending| pending.states.contains(
                        smithay::reexports::wayland_protocols::xdg::shell::server::xdg_toplevel::State::Maximized,
                    )) {
                        state.unmaximize_request(surface.clone());
                    } else {
                        state.maximize_request(surface.clone());
                    }
                }
                #[cfg(feature = "xwayland")]
                WindowSurface::X11(surface) => {
                    use smithay::xwayland::xwm::XwmHandler;

                    if control == Control::Close {
                        let _ = surface.close();
                    } else if surface.is_maximized() {
                        if let Some(xwm) = &state.xwm {
                            XwmHandler::unmaximize_request(state, xwm.id(), surface.clone());
                        }
                    } else {
                        state.maximize_request_x11(surface);
                    }
                }
            }
        });
    }

    fn start_move<B: Backend>(
        seat: &Seat<dreemurrState<B>>,
        state: &mut dreemurrState<B>,
        window: &WindowElement,
        serial: Serial,
    ) {
        match window.0.underlying_surface() {
            WindowSurface::Wayland(surface) => {
                let seat = seat.clone();
                let surface = surface.clone();
                state.handle.insert_idle(move |state| state.move_request_xdg(&surface, &seat, serial));
            }
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(surface) => {
                let surface = surface.clone();
                state.handle.insert_idle(move |state| state.move_request_x11(&surface));
            }
        }
    }

    pub fn clicked<B: Backend>(
        &self, seat: &Seat<dreemurrState<B>>, state: &mut dreemurrState<B>,
        window: &WindowElement, serial: Serial,
    ) {
        if let Some(control) = self.control_at_pointer() {
            Self::run_control(control, state, window);
        } else if self.pointer_loc.is_some() {
            Self::start_move(seat, state, window, serial);
        }
    }

    pub fn touch_down<B: Backend>(
        &self, seat: &Seat<dreemurrState<B>>, state: &mut dreemurrState<B>,
        window: &WindowElement, serial: Serial,
    ) {
        if self.pointer_loc.is_some() && self.control_at_pointer().is_none() {
            Self::start_move(seat, state, window, serial);
        }
    }

    pub fn touch_up<B: Backend>(
        &self, _seat: &Seat<dreemurrState<B>>, state: &mut dreemurrState<B>, window: &WindowElement,
    ) {
        if let Some(control) = self.control_at_pointer() {
            Self::run_control(control, state, window);
        }
    }

    pub fn redraw(&mut self, width: i32) {
        self.width = width;
        self.background.update((width, HEADER_BAR_HEIGHT), BACKGROUND);
        let hovered = self.control_at_pointer();
        for (button, control) in self.buttons.iter_mut().zip(Control::ALL) {
            let color = match (hovered == Some(control), control) {
                (true, Control::Close) => CLOSE_HOVER,
                (true, _) => BUTTON_HOVER,
                (false, _) => BACKGROUND,
            };
            button.update((BUTTON_WIDTH, HEADER_BAR_HEIGHT), color);
        }
    }
}

impl<R: Renderer> AsRenderElements<R> for HeaderBar {
    type RenderElement = SolidColorRenderElement;

    fn render_elements<C: From<Self::RenderElement>>(
        &self, _renderer: &mut R, location: Point<i32, Physical>, scale: Scale<f64>, alpha: f32,
    ) -> Vec<C> {
        let mut elements = Vec::new();
        for (index, _, x) in self.controls() {
            let offset = Point::<i32, Logical>::from((x, 0));
            for (position, stroke) in &self.icons[index] {
                elements.push(SolidColorRenderElement::from_buffer(
                    stroke, location + (offset + *position).to_physical_precise_round(scale),
                    scale, alpha, Kind::Unspecified,
                ).into());
            }
            elements.push(SolidColorRenderElement::from_buffer(
                &self.buttons[index], location + offset.to_physical_precise_round(scale),
                scale, alpha, Kind::Unspecified,
            ).into());
        }
        elements.push(SolidColorRenderElement::from_buffer(
            &self.background, location, scale, alpha, Kind::Unspecified,
        ).into());
        elements
    }
}

impl WindowElement {
    pub fn decoration_state(&self) -> RefMut<'_, WindowState> {
        self.user_data().insert_if_missing(|| {
            RefCell::new(WindowState { is_ssd: false, header_bar: HeaderBar::default() })
        });

        self.user_data().get::<RefCell<WindowState>>().unwrap().borrow_mut()
    }

    pub fn set_ssd(&self, ssd: bool) {
        self.decoration_state().is_ssd = ssd;
    }
}
