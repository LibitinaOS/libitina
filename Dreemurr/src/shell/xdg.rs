use std::cell::RefCell;

use smithay::{
    desktop::{
        PopupKeyboardGrab, PopupKind, PopupPointerGrab, PopupUngrabStrategy, Space, Window,
        WindowSurfaceType, find_popup_root_surface, get_popup_toplevel_coords, layer_map_for_output,
    },
    input::{Seat, pointer::Focus},
    output::Output,
    reexports::{
        wayland_protocols::xdg::{decoration as xdg_decoration, shell::server::xdg_toplevel},
        wayland_server::{
            Resource,
            protocol::{wl_output, wl_seat, wl_surface::WlSurface},
        },
    },
    utils::{Logical, Point, Rectangle, Serial},
    wayland::{
        compositor::with_states,
        seat::WaylandFocus,
        shell::xdg::{
            Configure, PopupSurface, PositionerState, ToplevelSurface, XdgShellHandler,
            XdgShellState,
        },
    },
};
use tracing::{trace, warn};

use crate::{
    focus::KeyboardFocusTarget,
    shell::{TouchMoveSurfaceGrab, TouchResizeSurfaceGrab},
    state::{dreemurrState, Backend},
};

use super::{
    FullscreenSurface, PointerMoveSurfaceGrab, PointerResizeSurfaceGrab, ResizeData, ResizeEdge, ResizeState,
    SurfaceData, WindowElement, fullscreen_output_geometry, place_new_window,
};

#[derive(Default)]
struct MaximizedLocation(RefCell<Option<Point<i32, Logical>>>);

impl<BackendData: Backend> XdgShellHandler for dreemurrState<BackendData> {
    fn xdg_shell_state(&mut self) -> &mut XdgShellState {
        &mut self.xdg_shell_state
    }

    fn new_toplevel(&mut self, surface: ToplevelSurface) {
        // Do not send a configure here, the initial configure
        // of a xdg_surface has to be sent during the commit if
        // the surface is not already configured
        let window = WindowElement(Window::new_wayland_window(surface.clone()));
        place_new_window(&mut self.space, self.pointer.current_location(), &window);

    }

    fn new_popup(&mut self, surface: PopupSurface, _positioner: PositionerState) {
        // Do not send a configure here, the initial configure
        // of a xdg_surface has to be sent during the commit if
        // the surface is not already configured

        self.unconstrain_popup(&surface);

        if let Err(err) = self.popups.track_popup(PopupKind::from(surface)) {
            warn!("Failed to track popup: {}", err);
        }
    }

    fn reposition_request(&mut self, surface: PopupSurface, positioner: PositionerState, token: u32) {
        surface.with_pending_state(|state| {
            let geometry = positioner.get_geometry();
            state.geometry = geometry;
            state.positioner = positioner;
        });
        self.unconstrain_popup(&surface);
        surface.send_repositioned(token);
    }

    fn move_request(&mut self, surface: ToplevelSurface, seat: wl_seat::WlSeat, serial: Serial) {
        let Some(seat) = Seat::<Self>::from_resource(&seat) else {
            return;
        };
        self.move_request_xdg(&surface, &seat, serial)
    }

    fn resize_request(
        &mut self,
        surface: ToplevelSurface,
        seat: wl_seat::WlSeat,
        serial: Serial,
        edges: xdg_toplevel::ResizeEdge,
    ) {
        let Some(seat) = Seat::<Self>::from_resource(&seat) else {
            return;
        };
        if edges == xdg_toplevel::ResizeEdge::None {
            return;
        }

        if let Some(touch) = seat.get_touch()
            && touch.has_grab(serial)
        {
            let start_data = touch.grab_start_data().unwrap();
            tracing::info!(?start_data);

            // If the client disconnects after requesting a move
            // we can just ignore the request
            let Some(window) = self.window_for_surface(surface.wl_surface()) else {
                tracing::info!("no window");
                return;
            };

            // If the focus was for a different surface, ignore the request.
            if start_data.focus.is_none()
                || !start_data
                    .focus
                    .as_ref()
                    .unwrap()
                    .0
                    .same_client_as(&surface.wl_surface().id())
            {
                tracing::info!("different surface");
                return;
            }
            let geometry = window.0.geometry();
            let loc = self.space.element_location(&window).unwrap();
            let (initial_window_location, initial_window_size) = (loc, geometry.size);

            with_states(surface.wl_surface(), move |states| {
                states
                    .data_map
                    .get::<RefCell<SurfaceData>>()
                    .unwrap()
                    .borrow_mut()
                    .resize_state = ResizeState::Resizing(ResizeData {
                    edges: edges.into(),
                    initial_window_location,
                    initial_window_size,
                });
            });

            surface.with_pending_state(|state| {
                state.states.set(xdg_toplevel::State::Resizing);
            });
            surface.send_pending_configure();

            let grab = TouchResizeSurfaceGrab {
                start_data,
                window,
                edges: edges.into(),
                initial_window_location,
                initial_window_size,
                last_window_size: initial_window_size,
            };

            touch.set_grab(self, grab, serial);
            return;
        }

        let Some(pointer) = seat.get_pointer() else {
            return;
        };

        // Check that this surface has a click grab.
        if !pointer.has_grab(serial) {
            return;
        }

        let start_data = pointer.grab_start_data().unwrap();

        let Some(window) = self.window_for_surface(surface.wl_surface()) else {
            return;
        };

        // If the focus was for a different surface, ignore the request.
        if start_data.focus.is_none()
            || !start_data
                .focus
                .as_ref()
                .unwrap()
                .0
                .same_client_as(&surface.wl_surface().id())
        {
            return;
        }

        let geometry = window.0.geometry();
        let loc = self.space.element_location(&window).unwrap();
        let (initial_window_location, initial_window_size) = (loc, geometry.size);

        with_states(surface.wl_surface(), move |states| {
            states
                .data_map
                .get::<RefCell<SurfaceData>>()
                .unwrap()
                .borrow_mut()
                .resize_state = ResizeState::Resizing(ResizeData {
                edges: edges.into(),
                initial_window_location,
                initial_window_size,
            });
        });

        surface.with_pending_state(|state| {
            state.states.set(xdg_toplevel::State::Resizing);
        });
        surface.send_pending_configure();

        let grab = PointerResizeSurfaceGrab {
            start_data,
            window,
            edges: edges.into(),
            initial_window_location,
            initial_window_size,
            last_window_size: initial_window_size,
        };

        pointer.set_grab(self, grab, serial, Focus::Clear);
    }

    fn ack_configure(&mut self, surface: WlSurface, configure: Configure) {
        if let Configure::Toplevel(configure) = configure {
            with_states(&surface, |states| {
                let Some(data) = states.data_map.get::<RefCell<SurfaceData>>() else {
                    return;
                };
                let mut data = data.borrow_mut();
                if let ResizeState::WaitingForFinalAck(resize_data, serial) = data.resize_state
                    && configure.serial.is_no_older_than(&serial)
                {
                    data.resize_state = ResizeState::WaitingForCommit(resize_data);
                }
            });

            let window = self
                .space
                .elements()
                .find(|element| element.wl_surface().as_deref() == Some(&surface));
            if let Some(window) = window {
                use xdg_decoration::zv1::server::zxdg_toplevel_decoration_v1::Mode;
                let is_ssd = configure
                    .state
                    .decoration_mode
                    .map(|mode| mode == Mode::ServerSide)
                    .unwrap_or(false);
                window.set_ssd(is_ssd);
            }
        }
    }

    fn fullscreen_request(&mut self, surface: ToplevelSurface, mut wl_output: Option<wl_output::WlOutput>) {
        // NOTE: This is only one part of the solution. We can set the
        // location and configure size here, but the surface should be rendered fullscreen
        // independently from its buffer size
        let wl_surface = surface.wl_surface();

        let output_geometry = fullscreen_output_geometry(wl_surface, wl_output.as_ref(), &mut self.space);

        if let Some(geometry) = output_geometry {
            let output = wl_output
                .as_ref()
                .and_then(Output::from_resource)
                .unwrap_or_else(|| self.space.outputs().next().unwrap().clone());
            let client = match self.display_handle.get_client(wl_surface.id()) {
                Ok(client) => client,
                Err(_) => return,
            };
            for output in output.client_outputs(&client) {
                wl_output = Some(output);
            }
            let window = self
                .space
                .elements()
                .find(|window| window.wl_surface().map(|s| &*s == wl_surface).unwrap_or(false))
                .unwrap();

            surface.with_pending_state(|state| {
                state.states.set(xdg_toplevel::State::Fullscreen);
                state.size = Some(geometry.size);
                state.fullscreen_output = wl_output;
            });
            output.user_data().insert_if_missing(FullscreenSurface::default);
            output
                .user_data()
                .get::<FullscreenSurface>()
                .unwrap()
                .set(window.clone());
            trace!("Fullscreening: {:?}", window);
        }

        // The protocol demands us to always reply with a configure,
        // regardless of we fulfilled the request or not
        if surface.is_initial_configure_sent() {
            surface.send_configure();
        } else {
            // Will be sent during initial configure
        }
    }

    fn unfullscreen_request(&mut self, surface: ToplevelSurface) {
        let ret = surface.with_pending_state(|state| {
            state.states.unset(xdg_toplevel::State::Fullscreen);
            state.size = None;
            state.fullscreen_output.take()
        });
        if let Some(output) = ret {
            let output = Output::from_resource(&output).unwrap();
            if let Some(fullscreen) = output.user_data().get::<FullscreenSurface>() {
                trace!("Unfullscreening: {:?}", fullscreen.get());
                fullscreen.clear();
                self.backend_data.reset_buffers(&output);
            }
        }

        // The protocol demands us to always reply with a configure,
        // regardless of we fulfilled the request or not
        if surface.is_initial_configure_sent() {
            surface.send_configure();
        } else {
            // Will be sent during initial configure
        }
    }

    fn minimize_request(&mut self, surface: ToplevelSurface) {
        if let Some(window) = self.window_for_surface(surface.wl_surface()) {
            self.minimize_window(&window);
        }
    }

    fn maximize_request(&mut self, surface: ToplevelSurface) {
        if let Some(window) = self.window_for_surface(surface.wl_surface()) {
            let outputs = self.space.outputs_for_element(&window);
            if let Some(output) = outputs.first().or_else(|| self.space.outputs().next())
                && let Some(geometry) = self.space.output_geometry(output)
                && let Some(location) = self.space.element_location(&window)
            {
                let zone = layer_map_for_output(output).non_exclusive_zone();
                let mut size = zone.size;
                let changed = surface.with_pending_state(|state| {
                    use xdg_decoration::zv1::server::zxdg_toplevel_decoration_v1::Mode;
                    if state.decoration_mode == Some(Mode::ServerSide) {
                        size.h = (size.h - super::ssd::HEADER_BAR_HEIGHT).max(1);
                    }
                    state.size = Some(size);
                    state.states.set(xdg_toplevel::State::Maximized)
                });
                if changed {
                    window.user_data().insert_if_missing(MaximizedLocation::default);
                    window.user_data().get::<MaximizedLocation>().unwrap().0.replace(Some(location));
                }
                self.space.map_element(window, geometry.loc + zone.loc, false);
            }
        }
        if surface.is_initial_configure_sent() {
            surface.send_configure();
        }
    }

    fn unmaximize_request(&mut self, surface: ToplevelSurface) {
        let changed = surface.with_pending_state(|state| {
            if state.states.unset(xdg_toplevel::State::Maximized) {
                state.size = None;
                true
            } else {
                false
            }
        });
        if changed
            && let Some(window) = self.window_for_surface(surface.wl_surface())
            && let Some(location) = window.user_data().get::<MaximizedLocation>().and_then(|data| data.0.take())
        {
            self.space.map_element(window, location, false);
        }
        if surface.is_initial_configure_sent() {
            surface.send_configure();
        }
    }

    fn grab(&mut self, surface: PopupSurface, seat: wl_seat::WlSeat, serial: Serial) {
        let seat: Seat<dreemurrState<BackendData>> = Seat::from_resource(&seat).unwrap();
        let kind = PopupKind::Xdg(surface);
        if let Some(root) = find_popup_root_surface(&kind).ok().and_then(|root| {
            self.space
                .elements()
                .find(|w| w.wl_surface().map(|s| *s == root).unwrap_or(false))
                .cloned()
                .map(KeyboardFocusTarget::from)
                .or_else(|| {
                    self.space
                        .outputs()
                        .find_map(|o| {
                            let map = layer_map_for_output(o);
                            map.layer_for_surface(&root, WindowSurfaceType::TOPLEVEL).cloned()
                        })
                        .map(KeyboardFocusTarget::LayerSurface)
                })
        }) {
            let ret = self.popups.grab_popup(root, kind, &seat, serial);

            if let Ok(mut grab) = ret {
                if let Some(keyboard) = seat.get_keyboard() {
                    if keyboard.is_grabbed()
                        && !(keyboard.has_grab(serial)
                            || keyboard.has_grab(grab.previous_serial().unwrap_or(serial)))
                    {
                        grab.ungrab(PopupUngrabStrategy::All);
                        return;
                    }
                    keyboard.set_focus(self, grab.current_grab(), serial);
                    keyboard.set_grab(self, PopupKeyboardGrab::new(&grab), serial);
                }
                if let Some(pointer) = seat.get_pointer() {
                    if pointer.is_grabbed()
                        && !(pointer.has_grab(serial)
                            || pointer.has_grab(grab.previous_serial().unwrap_or_else(|| grab.serial())))
                    {
                        grab.ungrab(PopupUngrabStrategy::All);
                        return;
                    }
                    pointer.set_grab(self, PopupPointerGrab::new(&grab), serial, Focus::Keep);
                }
            }
        }
    }
}

impl<BackendData: Backend> dreemurrState<BackendData> {
    pub fn move_request_xdg(&mut self, surface: &ToplevelSurface, seat: &Seat<Self>, serial: Serial) {
        if let Some(touch) = seat.get_touch()
            && touch.has_grab(serial)
        {
            let start_data = touch.grab_start_data().unwrap();

            // If the client disconnects after requesting a move
            // we can just ignore the request
            let Some(window) = self.window_for_surface(surface.wl_surface()) else {
                return;
            };

            // If the focus was for a different surface, ignore the request.
            if start_data.focus.is_none()
                || !start_data
                    .focus
                    .as_ref()
                    .unwrap()
                    .0
                    .same_client_as(&surface.wl_surface().id())
            {
                return;
            }

            let mut initial_window_location = self.space.element_location(&window).unwrap();

            // If surface is maximized then unmaximize it
            let changed = surface.with_pending_state(|state| {
                if state.states.unset(xdg_toplevel::State::Maximized) {
                    state.size = None;
                    true
                } else {
                    false
                }
            });
            if changed {
                surface.send_configure();

                // NOTE: In real compositor mouse location should be mapped to a new window size
                // For example, you could:
                // 1) transform mouse pointer position from compositor space to window space (location relative)
                // 2) divide the x coordinate by width of the window to get the percentage
                //   - 0.0 would be on the far left of the window
                //   - 0.5 would be in middle of the window
                //   - 1.0 would be on the far right of the window
                // 3) multiply the percentage by new window width
                // 4) by doing that, drag will look a lot more natural
                //
                // but for dreemurr needs setting location to pointer location is fine
                initial_window_location = start_data.location.to_i32_round();
            }

            let grab = TouchMoveSurfaceGrab {
                start_data,
                window,
                initial_window_location,
            };

            touch.set_grab(self, grab, serial);
            return;
        }

        let Some(pointer) = seat.get_pointer() else {
            return;
        };

        // Check that this surface has a click grab.
        if !pointer.has_grab(serial) {
            return;
        }

        let start_data = pointer.grab_start_data().unwrap();

        // If the client disconnects after requesting a move
        // we can just ignore the request
        let Some(window) = self.window_for_surface(surface.wl_surface()) else {
            return;
        };

        // If the focus was for a different surface, ignore the request.
        if start_data.focus.is_none()
            || !start_data
                .focus
                .as_ref()
                .unwrap()
                .0
                .same_client_as(&surface.wl_surface().id())
        {
            return;
        }

        let mut initial_window_location = self.space.element_location(&window).unwrap();

        // If surface is maximized then unmaximize it
        let changed = surface.with_pending_state(|state| {
            if state.states.unset(xdg_toplevel::State::Maximized) {
                state.size = None;
                true
            } else {
                false
            }
        });
        if changed {
            surface.send_configure();

            // NOTE: In real compositor mouse location should be mapped to a new window size
            // For example, you could:
            // 1) transform mouse pointer position from compositor space to window space (location relative)
            // 2) divide the x coordinate by width of the window to get the percentage
            //   - 0.0 would be on the far left of the window
            //   - 0.5 would be in middle of the window
            //   - 1.0 would be on the far right of the window
            // 3) multiply the percentage by new window width
            // 4) by doing that, drag will look a lot more natural
            //
            // but for dreemurr needs setting location to pointer location is fine
            let pos = pointer.current_location();
            initial_window_location = (pos.x as i32, pos.y as i32).into();
        }

        let grab = PointerMoveSurfaceGrab {
            start_data,
            window,
            initial_window_location,
        };

        pointer.set_grab(self, grab, serial, Focus::Clear);
    }

    pub(super) fn unconstrain_popup(&self, popup: &PopupSurface) {
        let kind = PopupKind::Xdg(popup.clone());
        let Ok(root) = find_popup_root_surface(&kind) else {
            return;
        };
        let Some(mut target) = self.popup_output_bounds(&root) else {
            return;
        };

        // The positioner is relative to the immediate parent's geometry.
        target.loc -= get_popup_toplevel_coords(&kind);
        popup.with_pending_state(|state| {
            state.geometry = state.positioner.get_unconstrained_geometry(target);
        });
    }

    fn popup_output_bounds(&self, root: &WlSurface) -> Option<Rectangle<i32, Logical>> {
        if let Some(window) = self.window_for_surface(root) {
            let window_geo = self.space.element_geometry(&window)?;
            let outputs = self.space.outputs_for_element(&window);
            let output = outputs
                .iter()
                .max_by_key(|output| {
                    self.space.output_geometry(output)
                        .and_then(|geometry| geometry.intersection(window_geo))
                        .map_or(0, |overlap| i64::from(overlap.size.w) * i64::from(overlap.size.h))
                })
                .or_else(|| self.space.output_under(window_geo.loc.to_f64()).next())
                .or_else(|| self.space.outputs().next())?;
            let mut bounds = self.space.output_geometry(output)?;
            bounds.loc -= window_geo.loc;
            if window.decoration_state().is_ssd {
                bounds.loc.y -= super::ssd::HEADER_BAR_HEIGHT;
            }
            return Some(bounds);
        }

        self.space.outputs().find_map(|output| {
            let map = layer_map_for_output(output);
            let layer = map.layer_for_surface(root, WindowSurfaceType::TOPLEVEL)?;
            let geometry = map.layer_geometry(layer)?;
            // Layer positions are already output-local, including on secondary displays.
            let mut bounds = Rectangle::from_size(self.space.output_geometry(output)?.size);
            bounds.loc -= geometry.loc;
            Some(bounds)
        })
    }
}

/// Should be called on `WlSurface::commit` of xdg toplevel
pub(super) fn handle_toplevel_commit(space: &mut Space<WindowElement>, window: WindowElement, surface: &WlSurface) -> Option<()> {
    if window.0.toplevel().is_none() {
        return None;
    }
    let resize_data = with_states(surface, |states| {
        let mut data = states.data_map.get::<RefCell<SurfaceData>>()?.borrow_mut();
        let resize_data = match data.resize_state {
            ResizeState::Resizing(resize_data) | ResizeState::WaitingForFinalAck(resize_data, _) => resize_data,
            ResizeState::WaitingForCommit(resize_data) => {
                data.resize_state = ResizeState::NotResizing;
                resize_data
            }
            ResizeState::NotResizing => return None,
        };

        Some(resize_data)
    })?;
    let edges = resize_data.edges;
    if !edges.intersects(ResizeEdge::TOP_LEFT) {
        return Some(());
    }

    let mut location = space.element_location(&window)?;
    let previous = location;
    let requested = resize_data.initial_window_location;
    let delta = resize_data.initial_window_size - window.0.geometry().size;
    if edges.intersects(ResizeEdge::LEFT) {
        location.x = requested.x + delta.w;
    }
    if edges.intersects(ResizeEdge::TOP) {
        location.y = requested.y + delta.h;
    }
    if location != previous {
        space.map_element(window, location, false);
    }
    Some(())
}
