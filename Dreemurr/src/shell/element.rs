use std::{borrow::Cow, time::Duration};

use smithay::{
    backend::{
        input::{ButtonState, InputTime},
        renderer::{
            ImportAll, ImportMem, Renderer, Texture,
            element::{
                AsRenderElements, Kind, memory::MemoryRenderBufferRenderElement, solid::SolidColorRenderElement,
                surface::{WaylandSurfaceRenderElement, render_elements_from_surface_tree},
            },
        },
    },
    desktop::{
        PopupManager, Window, WindowSurface, WindowSurfaceType, space::SpaceElement, utils::OutputPresentationFeedback,
    },
    input::{
        Seat,
        pointer::{
            AxisFrame, ButtonEvent, CursorImageStatus, GestureHoldBeginEvent, GestureHoldEndEvent, GesturePinchBeginEvent,
            GesturePinchEndEvent, GesturePinchUpdateEvent, GestureSwipeBeginEvent, GestureSwipeEndEvent,
            GestureSwipeUpdateEvent, MotionEvent, PointerTarget, RelativeMotionEvent,
        },
        tablet::tool::TabletToolTarget,
        touch::{FrameMarker, TouchTarget},
    },
    output::Output,
    reexports::{
        wayland_protocols::wp::presentation_time::server::wp_presentation_feedback,
        wayland_server::protocol::wl_surface::WlSurface,
    },
    render_elements,
    utils::{IsAlive, Logical, Physical, Point, Rectangle, Scale, Serial, user_data::UserDataMap},
    wayland::{compositor::SurfaceData as WlSurfaceData, dmabuf::DmabufFeedback, seat::WaylandFocus},
};

use super::{
    corners::{CornerHistory, RoundedElement, RoundedRect},
    shadow::WindowShadow,
    ssd::HEADER_BAR_HEIGHT,
    ResizeEdge,
};
use crate::{dreemurrState, focus::PointerFocusTarget, state::Backend};

#[derive(Debug, Clone, PartialEq)]
pub struct WindowElement(pub Window);

impl WindowElement {
    pub(super) fn round_corners(&self) -> bool {
        use smithay::reexports::wayland_protocols::xdg::shell::server::xdg_toplevel::State;

        match self.0.underlying_surface() {
            WindowSurface::Wayland(surface) => surface.with_committed_state(|state| {
                state.is_none_or(|state| {
                    !state.states.contains(State::Maximized) && !state.states.contains(State::Fullscreen)
                })
            }),
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(surface) => {
                !surface.is_override_redirect() && !surface.is_maximized() && !surface.is_fullscreen()
            }
        }
    }

    pub fn surface_under(
        &self,
        location: Point<f64, Logical>,
        window_type: WindowSurfaceType,
    ) -> Option<(PointerFocusTarget, Point<i32, Logical>)> {
        let decorated = self.decoration_state().is_ssd;
        let offset: Point<i32, Logical> = if decorated { (0, HEADER_BAR_HEIGHT).into() } else { Point::default() };
        let client_location = location - offset.to_f64();

        let popup_types = window_type & (WindowSurfaceType::POPUP | WindowSurfaceType::SUBSURFACE);
        if popup_types.contains(WindowSurfaceType::POPUP)
            && let WindowSurface::Wayland(_) = self.0.underlying_surface()
            && let Some((surface, loc)) = self.0.surface_under(client_location, popup_types)
        {
            return Some((PointerFocusTarget::WlSurface(surface), loc + offset));
        }
        let bounds = SpaceElement::geometry(self);
        if window_type.contains(WindowSurfaceType::TOPLEVEL) {
            let edges = Self::resize_border(bounds, location);
            // Leave client-side grip areas to clients that supply an outer frame.
            if !edges.is_empty() && (decorated || self.0.bbox() == self.0.geometry()) {
                let edges = edges & self.resizable_edges();
                if !edges.is_empty() {
                    return Some((PointerFocusTarget::SSD(SSD(self.clone(), edges)), bounds.loc));
                }
            }
        }
        // Client-side decorations can place their invisible resize grips outside the XDG geometry.
        if bounds.to_f64().contains(location)
            && !RoundedRect::contains(bounds, location)
            && self.round_corners() && !self.is_snapped()
        {
            return None;
        }
        if decorated && window_type.contains(WindowSurfaceType::TOPLEVEL)
            && Rectangle::new(bounds.loc, (bounds.size.w, HEADER_BAR_HEIGHT).into())
                .to_f64().contains(location)
        {
            return Some((PointerFocusTarget::SSD(SSD(self.clone(), ResizeEdge::NONE)), bounds.loc));
        }

        let surface_under = self.0.surface_under(client_location, window_type - WindowSurfaceType::POPUP);
        let (under, loc) = match self.0.underlying_surface() {
            WindowSurface::Wayland(_) => {
                surface_under.map(|(surface, loc)| (PointerFocusTarget::WlSurface(surface), loc))
            }
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(s) => {
                surface_under.map(|(_, loc)| (PointerFocusTarget::X11Surface(s.clone()), loc))
            }
        }?;
        Some((under, loc + offset))
    }

    fn resize_border(bounds: Rectangle<i32, Logical>, point: Point<f64, Logical>) -> ResizeEdge {
        const BORDER: f64 = 5.0;
        if !bounds.to_f64().contains(point) {
            return ResizeEdge::NONE;
        }
        let local = point - bounds.loc.to_f64();
        let size = bounds.size.to_f64();
        let horizontal = if local.x < BORDER.min(size.w / 2.0) {
            ResizeEdge::LEFT
        } else if size.w - local.x <= BORDER.min(size.w / 2.0) {
            ResizeEdge::RIGHT
        } else {
            ResizeEdge::NONE
        };
        let vertical = if local.y < BORDER.min(size.h / 2.0) {
            ResizeEdge::TOP
        } else if size.h - local.y <= BORDER.min(size.h / 2.0) {
            ResizeEdge::BOTTOM
        } else {
            ResizeEdge::NONE
        };
        horizontal | vertical
    }

    pub fn with_surfaces<F>(&self, processor: F)
    where
        F: FnMut(&WlSurface, &WlSurfaceData),
    {
        self.0.with_surfaces(processor);
    }

    pub fn send_frame<T, F>(
        &self,
        output: &Output,
        time: T,
        throttle: Option<Duration>,
        primary_scan_out_output: F,
    ) where
        T: Into<Duration>,
        F: FnMut(&WlSurface, &WlSurfaceData) -> Option<Output> + Copy,
    {
        self.0.send_frame(output, time, throttle, primary_scan_out_output)
    }

    pub fn send_dmabuf_feedback<'a, P, F>(
        &self,
        output: &Output,
        primary_scan_out_output: P,
        select_dmabuf_feedback: F,
    ) where
        P: FnMut(&WlSurface, &WlSurfaceData) -> Option<Output> + Copy,
        F: Fn(&WlSurface, &WlSurfaceData) -> &'a DmabufFeedback + Copy,
    {
        self.0
            .send_dmabuf_feedback(output, primary_scan_out_output, select_dmabuf_feedback)
    }

    pub fn take_presentation_feedback<F1, F2>(
        &self,
        output_feedback: &mut OutputPresentationFeedback,
        primary_scan_out_output: F1,
        presentation_feedback_flags: F2,
    ) where
        F1: FnMut(&WlSurface, &WlSurfaceData) -> Option<Output> + Copy,
        F2: FnMut(&WlSurface, &WlSurfaceData) -> wp_presentation_feedback::Kind + Copy,
    {
        self.0.take_presentation_feedback(
            output_feedback,
            primary_scan_out_output,
            presentation_feedback_flags,
        )
    }

    #[cfg(feature = "xwayland")]
    #[inline]
    pub fn is_x11(&self) -> bool {
        self.0.is_x11()
    }

    #[inline]
    pub fn is_wayland(&self) -> bool {
        self.0.is_wayland()
    }

    #[inline]
    pub fn wl_surface(&self) -> Option<Cow<'_, WlSurface>> {
        self.0.wl_surface()
    }

    #[inline]
    pub fn user_data(&self) -> &UserDataMap {
        self.0.user_data()
    }
}

impl IsAlive for WindowElement {
    #[inline]
    fn alive(&self) -> bool {
        self.0.alive()
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct SSD(WindowElement, ResizeEdge);

impl IsAlive for SSD {
    #[inline]
    fn alive(&self) -> bool {
        self.0.alive()
    }
}

impl WaylandFocus for SSD {
    #[inline]
    fn wl_surface(&self) -> Option<Cow<'_, WlSurface>> {
        self.0.wl_surface()
    }
}

impl<BackendData: Backend> PointerTarget<dreemurrState<BackendData>> for SSD {
    fn enter(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        data: &mut dreemurrState<BackendData>,
        event: &MotionEvent,
    ) {
        if !self.1.is_empty() {
            data.cursor_status = CursorImageStatus::Named(self.1.cursor());
            return;
        }
        let mut state = self.0.decoration_state();
        if state.is_ssd {
            state.header_bar.pointer_enter(event.location);
        }
    }
    fn motion(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        data: &mut dreemurrState<BackendData>,
        event: &MotionEvent,
    ) {
        if !self.1.is_empty() {
            data.cursor_status = CursorImageStatus::Named(self.1.cursor());
            return;
        }
        let mut state = self.0.decoration_state();
        if state.is_ssd {
            state.header_bar.pointer_enter(event.location);
        }
    }
    fn relative_motion(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _event: &RelativeMotionEvent,
    ) {
    }
    fn button(
        &self,
        seat: &Seat<dreemurrState<BackendData>>,
        data: &mut dreemurrState<BackendData>,
        event: &ButtonEvent,
    ) {
        const BTN_LEFT: u32 = 0x110;
        if event.button == BTN_LEFT && event.state == ButtonState::Pressed {
            if !self.1.is_empty() {
                let window = self.0.clone();
                let edges = self.1;
                let seat = seat.clone();
                let serial = event.serial;
                data.handle.insert_idle(move |data| data.start_pointer_resize(window, &seat, serial, edges));
                return;
            }
            let state = self.0.decoration_state();
            if state.is_ssd {
                state.header_bar.clicked(seat, data, &self.0, event.serial);
            }
        }
    }
    fn axis(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _frame: AxisFrame,
    ) {
    }
    fn frame(&self, _seat: &Seat<dreemurrState<BackendData>>, _data: &mut dreemurrState<BackendData>) {}
    fn leave(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        data: &mut dreemurrState<BackendData>,
        _serial: Serial,
        _time: InputTime,
    ) {
        if !self.1.is_empty() {
            data.cursor_status = CursorImageStatus::default_named();
            return;
        }
        let mut state = self.0.decoration_state();
        if state.is_ssd {
            state.header_bar.pointer_leave();
        }
    }
    fn gesture_swipe_begin(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _event: &GestureSwipeBeginEvent,
    ) {
    }
    fn gesture_swipe_update(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _event: &GestureSwipeUpdateEvent,
    ) {
    }
    fn gesture_swipe_end(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _event: &GestureSwipeEndEvent,
    ) {
    }
    fn gesture_pinch_begin(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _event: &GesturePinchBeginEvent,
    ) {
    }
    fn gesture_pinch_update(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _event: &GesturePinchUpdateEvent,
    ) {
    }
    fn gesture_pinch_end(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _event: &GesturePinchEndEvent,
    ) {
    }
    fn gesture_hold_begin(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _event: &GestureHoldBeginEvent,
    ) {
    }
    fn gesture_hold_end(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _event: &GestureHoldEndEvent,
    ) {
    }
}

impl<BackendData: Backend> TouchTarget<dreemurrState<BackendData>> for SSD {
    fn down(
        &self,
        seat: &Seat<dreemurrState<BackendData>>,
        data: &mut dreemurrState<BackendData>,
        event: &smithay::input::touch::DownEvent,
    ) {
        if !self.1.is_empty() {
            let window = self.0.clone();
            let edges = self.1;
            let seat = seat.clone();
            let serial = event.serial;
            data.handle.insert_idle(move |data| data.start_touch_resize(window, &seat, serial, edges));
            return;
        }
        let mut state = self.0.decoration_state();
        if state.is_ssd && self.1.is_empty() {
            state.header_bar.pointer_enter(event.location);
            state.header_bar.touch_down(seat, data, &self.0, event.serial);
        }
    }

    fn up(
        &self,
        seat: &Seat<dreemurrState<BackendData>>,
        data: &mut dreemurrState<BackendData>,
        _event: &smithay::input::touch::UpEvent,
    ) {
        let state = self.0.decoration_state();
        if state.is_ssd && self.1.is_empty() {
            state.header_bar.touch_up(seat, data, &self.0);
        }
    }

    fn motion(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        event: &smithay::input::touch::MotionEvent,
    ) {
        let mut state = self.0.decoration_state();
        if state.is_ssd && self.1.is_empty() {
            state.header_bar.pointer_enter(event.location);
        }
    }

    fn frame(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _marker: FrameMarker,
    ) {
    }

    fn cancel(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _marker: FrameMarker,
    ) {
    }

    fn shape(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _event: &smithay::input::touch::ShapeEvent,
    ) {
    }

    fn orientation(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _event: &smithay::input::touch::OrientationEvent,
    ) {
    }

    fn last_frame(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
    ) -> Option<FrameMarker> {
        // It would be more correct to store the marker on frame and cancel,
        // but since we're ignoring those anyway, no need for the added complexity.
        None
    }
}

impl<BackendData: Backend> TabletToolTarget<dreemurrState<BackendData>> for SSD {
    fn proximity_in(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _tool_descriptor: &smithay::backend::input::TabletToolDescriptor,
        _tablet: &smithay::input::tablet::Tablet,
        _serial: Serial,
    ) {
    }

    fn proximity_out(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _tool_descriptor: &smithay::backend::input::TabletToolDescriptor,
    ) {
        let mut state = self.0.decoration_state();
        if state.is_ssd && self.1.is_empty() {
            state.header_bar.pointer_leave();
        }
    }

    fn down(
        &self,
        seat: &Seat<dreemurrState<BackendData>>,
        data: &mut dreemurrState<BackendData>,
        _tool_descriptor: &smithay::backend::input::TabletToolDescriptor,
        event: &smithay::input::tablet::tool::DownEvent,
    ) {
        let state = self.0.decoration_state();
        if state.is_ssd && self.1.is_empty() {
            state.header_bar.touch_down(seat, data, &self.0, event.serial);
        }
    }

    fn up(
        &self,
        seat: &Seat<dreemurrState<BackendData>>,
        data: &mut dreemurrState<BackendData>,
        _tool_descriptor: &smithay::backend::input::TabletToolDescriptor,
        _event: &smithay::input::tablet::tool::UpEvent,
    ) {
        let state = self.0.decoration_state();
        if state.is_ssd && self.1.is_empty() {
            state.header_bar.touch_up(seat, data, &self.0);
        }
    }

    fn motion(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _tool_descriptor: &smithay::backend::input::TabletToolDescriptor,
        event: &smithay::input::tablet::tool::MotionEvent,
    ) {
        let mut state = self.0.decoration_state();
        if state.is_ssd && self.1.is_empty() {
            state.header_bar.pointer_enter(event.location);
        }
    }

    fn button(
        &self,
        seat: &Seat<dreemurrState<BackendData>>,
        data: &mut dreemurrState<BackendData>,
        _tool_descriptor: &smithay::backend::input::TabletToolDescriptor,
        event: &smithay::input::tablet::tool::ButtonEvent,
    ) {
        let state = self.0.decoration_state();
        if state.is_ssd && self.1.is_empty() {
            state.header_bar.clicked(seat, data, &self.0, event.serial);
        }
    }

    fn axis(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _tool_descriptor: &smithay::backend::input::TabletToolDescriptor,
        _frame: smithay::input::tablet::tool::AxisFrame,
    ) {
    }

    fn frame(
        &self,
        _seat: &Seat<dreemurrState<BackendData>>,
        _data: &mut dreemurrState<BackendData>,
        _tool_descriptor: &smithay::backend::input::TabletToolDescriptor,
        _time: InputTime,
    ) {
    }
}

impl SpaceElement for WindowElement {
    fn geometry(&self) -> Rectangle<i32, Logical> {
        let mut geo = SpaceElement::geometry(&self.0);
        if self.decoration_state().is_ssd {
            geo.size.h += HEADER_BAR_HEIGHT;
        }
        geo
    }
    fn bbox(&self) -> Rectangle<i32, Logical> {
        let mut bbox = SpaceElement::bbox(&self.0);
        if self.decoration_state().is_ssd {
            bbox.size.h += HEADER_BAR_HEIGHT;
        }
        bbox
    }
    fn is_in_input_region(&self, point: &Point<f64, Logical>) -> bool {
        self.surface_under(*point, WindowSurfaceType::ALL).is_some()
    }
    fn z_index(&self) -> u8 {
        SpaceElement::z_index(&self.0)
    }

    fn set_activate(&self, activated: bool) {
        SpaceElement::set_activate(&self.0, activated);
    }
    fn output_enter(&self, output: &Output, overlap: Rectangle<i32, Logical>) {
        SpaceElement::output_enter(&self.0, output, overlap);
    }
    fn output_leave(&self, output: &Output) {
        SpaceElement::output_leave(&self.0, output);
    }
    #[profiling::function]
    fn refresh(&self) {
        SpaceElement::refresh(&self.0);
    }
}

render_elements!(
    pub WindowRenderElement<R> where R: ImportAll + ImportMem;
    Popup=WaylandSurfaceRenderElement<R>,
    Window=RoundedElement<WaylandSurfaceRenderElement<R>>,
    Decoration=RoundedElement<SolidColorRenderElement>,
    Shadow=MemoryRenderBufferRenderElement<R>,
);

impl<R: Renderer> std::fmt::Debug for WindowRenderElement<R> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Popup(element) => f.debug_tuple("Popup").field(element).finish(),
            Self::Window(_) => f.write_str("Window"),
            Self::Decoration(_) => f.write_str("Decoration"),
            Self::Shadow(_) => f.write_str("Shadow"),
            Self::_GenericCatcher(arg0) => f.debug_tuple("_GenericCatcher").field(arg0).finish(),
        }
    }
}

impl<R> AsRenderElements<R> for WindowElement
where
    R: Renderer + ImportAll + ImportMem,
    R::TextureId: Clone + Send + Texture + 'static,
{
    type RenderElement = WindowRenderElement<R>;

    fn render_elements<C: From<Self::RenderElement>>(
        &self,
        renderer: &mut R,
        location: Point<i32, Physical>,
        scale: Scale<f64>,
        alpha: f32,
    ) -> Vec<C> {
        self.render_window(renderer, location, scale, alpha, self.round_corners() && !self.is_snapped())
            .into_iter()
            .map(C::from)
            .collect()
    }
}

impl WindowElement {
    pub(crate) fn render_window<R>(
        &self,
        renderer: &mut R,
        location: Point<i32, Physical>,
        scale: Scale<f64>,
        alpha: f32,
        round_corners: bool,
    ) -> Vec<WindowRenderElement<R>>
    where
        R: Renderer + ImportAll + ImportMem,
        R::TextureId: Clone + Send + 'static,
    {
        let geometry = self.0.geometry();
        let shadow_bounds = SpaceElement::geometry(self);
        let mut bounds = shadow_bounds.to_physical_precise_round(scale);
        bounds.loc += location;
        let rounded = (round_corners && !bounds.is_empty()).then(|| RoundedRect::new(bounds, scale));
        self.user_data().insert_if_missing(|| std::cell::RefCell::new(CornerHistory::default()));
        let mut history = self.user_data().get::<std::cell::RefCell<CornerHistory>>().unwrap().borrow_mut();
        let mut frame = history.for_scale(scale);

        let mut decoration = self.decoration_state();
        let offset: Point<i32, Logical> = if decoration.is_ssd {
            (0, HEADER_BAR_HEIGHT).into()
        } else {
            Point::default()
        };
        let content_location = location + offset.to_physical_precise_round(scale);
        let mut elements = Vec::new();
        let content: Vec<WaylandSurfaceRenderElement<R>> = match self.0.underlying_surface() {
            WindowSurface::Wayland(surface) => {
                let surface = surface.wl_surface();
                for (popup, offset) in PopupManager::popups_for_surface(surface) {
                    let popup_location =
                        (geometry.loc + offset - popup.geometry().loc).to_physical_precise_round(scale);
                    elements.extend(render_elements_from_surface_tree(
                        renderer, popup.wl_surface(), content_location + popup_location,
                        scale, alpha, Kind::Unspecified,
                    ).into_iter().map(WindowRenderElement::Popup));
                }
                render_elements_from_surface_tree(
                    renderer, surface, content_location, scale, alpha, Kind::Unspecified,
                )
            }
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(surface) => surface.render_elements(renderer, content_location, scale, alpha),
        };

        if decoration.is_ssd && !content.is_empty() && !bounds.is_empty() {
            decoration.header_bar.redraw(geometry.size.w);
            let header: Vec<SolidColorRenderElement> = decoration.header_bar.render_elements(
                renderer, bounds.loc, scale, alpha,
            );
            elements.extend(header.into_iter().map(|element| {
                WindowRenderElement::Decoration(frame.wrap(element, rounded.as_ref(), scale))
            }));
        }
        let has_content = !content.is_empty();
        elements.extend(content.into_iter().map(|element| {
            WindowRenderElement::Window(frame.wrap(element, rounded.as_ref(), scale))
        }));
        if round_corners && has_content && WindowShadow::fits(shadow_bounds.size) {
            self.user_data().insert_if_missing(WindowShadow::default);
            let shadow = self.user_data().get::<WindowShadow>().unwrap();
            elements.extend(shadow.render(renderer, location, shadow_bounds, scale, alpha).map(WindowRenderElement::Shadow));
        }
        elements
    }
}
