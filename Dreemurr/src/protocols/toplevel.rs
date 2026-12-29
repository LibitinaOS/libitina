use crate::{dreemurrState, focus::KeyboardFocusTarget, shell::{WindowElement, FullscreenSurface}, state::Backend};
use smithay::{
    desktop::WindowSurface,
    output::Output,
    reexports::{
        wayland_protocols::xdg::shell::server::xdg_toplevel,
        wayland_protocols_wlr::foreign_toplevel::v1::server::{
            zwlr_foreign_toplevel_handle_v1::{self as handle, ZwlrForeignToplevelHandleV1},
            zwlr_foreign_toplevel_manager_v1::{self as manager, ZwlrForeignToplevelManagerV1},
        },
        wayland_server::{Client, DataInit, Dispatch, DisplayHandle, GlobalDispatch, New, Resource},
    },
    utils::{IsAlive, Logical, Point, SERIAL_COUNTER},
    wayland::{compositor::with_states, shell::xdg::{XdgShellHandler, XdgToplevelSurfaceData}},
};

#[derive(Debug, Default)]
pub(crate) struct ForeignToplevel {
    subscriptions: Vec<Subscription>,
    minimized: Vec<(WindowElement, Point<i32, Logical>, usize)>,
}

#[derive(Debug)]
struct Subscription {
    manager: ZwlrForeignToplevelManagerV1,
    windows: Vec<(ZwlrForeignToplevelHandleV1, Snapshot)>,
}

#[derive(Debug, PartialEq)]
struct Snapshot {
    window: WindowElement,
    title: String,
    app_id: String,
    states: Vec<handle::State>,
    outputs: Vec<Output>,
}

impl<B: Backend> dreemurrState<B> {
    pub(crate) fn minimize_window(&mut self, window: &WindowElement) {
        if !eligible(window) {
            return;
        }
        if let Some(location) = self.space.element_location(window) {
            for output in self.space.outputs() {
                if let Some(fullscreen) = output.user_data().get::<FullscreenSurface>()
                    && fullscreen.get().as_ref() == Some(window) {
                    fullscreen.clear();
                }
            }
            window.0.set_activated(false);
            if let Some(toplevel) = window.0.toplevel() {
                toplevel.send_pending_configure();
            }
            self.space.unmap_elem(window);
            self.foreign_toplevel.minimized.push((window.clone(), location, self.workspaces.active()));
            if let Some(keyboard) = self.seat.get_keyboard()
                && keyboard.current_focus() == Some(window.clone().into()) {
                let next = self.space.elements().next_back().cloned().map(Into::into);
                keyboard.set_focus(self, next, SERIAL_COUNTER.next_serial());
            }
        }
    }

    pub(crate) fn refresh_foreign_toplevels(&mut self) {
        let foreign = &mut self.foreign_toplevel;
        foreign.minimized.retain(|(window, _, _)| eligible(window));
        foreign.subscriptions.retain(|subscription| subscription.manager.is_alive());
        let focus = self.seat.get_keyboard().and_then(|keyboard| keyboard.current_focus());
        for subscription in &mut foreign.subscriptions {
            let Some(client) = subscription.manager.client() else { continue };
            let mut previous = std::mem::take(&mut subscription.windows);
            for (window, minimized) in self.space.elements().map(|w| (w, false))
                .chain(foreign.minimized.iter().filter_map(|(w, _, workspace)| {
                    (*workspace == self.workspaces.active()).then_some((w, true))
                }))
                .filter(|(window, _)| eligible(window))
            {
                let (title, app_id, maximized, fullscreen) = match window.0.underlying_surface() {
                    WindowSurface::Wayland(surface) => {
                        let (title, app_id) = with_states(surface.wl_surface(), |states| {
                            let data = states.data_map.get::<XdgToplevelSurfaceData>().unwrap().lock().unwrap();
                            (data.title.clone().unwrap_or_default(), data.app_id.clone().unwrap_or_default())
                        });
                        let current = surface.with_committed_state(|current| current.cloned().unwrap_or_default());
                        (title, app_id, current.states.contains(xdg_toplevel::State::Maximized),
                            current.states.contains(xdg_toplevel::State::Fullscreen))
                    }
                    #[cfg(feature = "xwayland")]
                    WindowSurface::X11(surface) => (surface.title(), surface.class(), surface.is_maximized(), surface.is_fullscreen()),
                };
                let mut states = Vec::new();
                if maximized { states.push(handle::State::Maximized); }
                if minimized { states.push(handle::State::Minimized); }
                if focus.as_ref() == Some(&KeyboardFocusTarget::Window(window.0.clone())) {
                    states.push(handle::State::Activated);
                }
                if fullscreen && subscription.manager.version() >= 2 { states.push(handle::State::Fullscreen); }
                let outputs = self.space.outputs_for_element(window);
                let snapshot = Snapshot { window: window.clone(), title, app_id, states, outputs };
                let (resource, old) = if let Some(index) = previous.iter().position(|(_, old)| &old.window == window) {
                    let (resource, old) = previous.swap_remove(index);
                    (resource, Some(old))
                } else {
                    let Ok(resource) = client.create_resource::<ZwlrForeignToplevelHandleV1, _, Self>(
                        &self.display_handle, subscription.manager.version(), window.clone(),
                    ) else { continue };
                    subscription.manager.toplevel(&resource);
                    (resource, None)
                };
                if resource.is_alive() && old.as_ref() != Some(&snapshot) {
                    if old.as_ref().is_none_or(|old| old.title != snapshot.title) { resource.title(snapshot.title.clone()); }
                    if old.as_ref().is_none_or(|old| old.app_id != snapshot.app_id) { resource.app_id(snapshot.app_id.clone()); }
                    if old.as_ref().is_none_or(|old| old.states != snapshot.states) {
                        resource.state(snapshot.states.iter().flat_map(|state| (*state as u32).to_ne_bytes()).collect());
                    }
                    if let Some(old) = &old {
                        for output in old.outputs.iter().filter(|output| !snapshot.outputs.contains(output)) {
                            for wl_output in output.client_outputs(&client) { resource.output_leave(&wl_output); }
                        }
                    }
                    for output in snapshot.outputs.iter().filter(|output| old.as_ref().is_none_or(|old| !old.outputs.contains(output))) {
                        for wl_output in output.client_outputs(&client) { resource.output_enter(&wl_output); }
                    }
                    resource.done();
                }
                subscription.windows.push((resource, snapshot));
            }
            for (resource, _) in previous {
                if resource.is_alive() { resource.closed(); }
            }
        }
    }
}

fn eligible(window: &WindowElement) -> bool {
    window.alive() && match window.0.underlying_surface() {
        WindowSurface::Wayland(surface) => smithay::backend::renderer::utils::with_renderer_surface_state(
            surface.wl_surface(), |state| state.buffer().is_some(),
        ).unwrap_or(false),
        #[cfg(feature = "xwayland")]
        WindowSurface::X11(surface) => surface.is_mapped() && !surface.is_override_redirect(),
    }
}

impl ForeignToplevel {
    pub(crate) fn new<B: Backend + 'static>(display: &DisplayHandle) -> Self {
        display.create_global::<dreemurrState<B>, ZwlrForeignToplevelManagerV1, ()>(2, ());
        Self::default()
    }

    fn restore<B: Backend>(state: &mut dreemurrState<B>, window: &WindowElement) {
        if let Some(index) = state.foreign_toplevel.minimized.iter().position(|(w, _, workspace)| w == window && *workspace == state.workspaces.active()) {
            let (window, location, _) = state.foreign_toplevel.minimized.swap_remove(index);
            state.space.map_element(window, location, false);
        }
    }
}

impl<B: Backend> GlobalDispatch<ZwlrForeignToplevelManagerV1, ()> for dreemurrState<B> {
    fn bind(state: &mut Self, _: &DisplayHandle, _: &Client, resource: New<ZwlrForeignToplevelManagerV1>, _: &(), init: &mut DataInit<'_, Self>) {
        let manager = init.init(resource, ());
        state.foreign_toplevel.subscriptions.push(Subscription { manager, windows: Vec::new() });
        state.refresh_foreign_toplevels();
    }

    fn can_view(client: Client, _: &()) -> bool { super::trusted(&client) }
}

impl<B: Backend> Dispatch<ZwlrForeignToplevelManagerV1, ()> for dreemurrState<B> {
    fn request(state: &mut Self, _: &Client, resource: &ZwlrForeignToplevelManagerV1, request: manager::Request, _: &(), _: &DisplayHandle, _: &mut DataInit<'_, Self>) {
        if matches!(request, manager::Request::Stop) {
            state.foreign_toplevel.subscriptions.retain(|subscription| &subscription.manager != resource);
            resource.finished();
        }
    }
}

impl<B: Backend> Dispatch<ZwlrForeignToplevelHandleV1, WindowElement> for dreemurrState<B> {
    fn request(state: &mut Self, _: &Client, resource: &ZwlrForeignToplevelHandleV1, request: handle::Request, window: &WindowElement, _: &DisplayHandle, _: &mut DataInit<'_, Self>) {
        if !eligible(window) || (!state.space.elements().any(|w| w == window)
            && !state.foreign_toplevel.minimized.iter().any(|(w, _, workspace)| w == window && *workspace == state.workspaces.active())) {
            return;
        }
        match request {
            handle::Request::Activate { seat } if state.seat.owns(&seat) => {
                ForeignToplevel::restore(state, window);
                if state.seat.get_keyboard().is_some_and(|keyboard| !keyboard.is_grabbed()) {
                    state.focus_window(window, SERIAL_COUNTER.next_serial());
                }
            }
            handle::Request::SetMinimized => state.minimize_window(window),
            handle::Request::UnsetMinimized => ForeignToplevel::restore(state, window),
            handle::Request::Close => match window.0.underlying_surface() {
                WindowSurface::Wayland(surface) => surface.send_close(),
                #[cfg(feature = "xwayland")]
                WindowSurface::X11(surface) => { let _ = surface.close(); }
            },
            handle::Request::SetRectangle { width, height, .. } if width < 0 || height < 0 => {
                resource.post_error(handle::Error::InvalidRectangle, "negative rectangle size");
            }
            handle::Request::SetMaximized | handle::Request::UnsetMaximized |
            handle::Request::SetFullscreen { .. } | handle::Request::UnsetFullscreen => {
                ForeignToplevel::restore(state, window);
                match window.0.underlying_surface() {
                    WindowSurface::Wayland(surface) => match request {
                        handle::Request::SetMaximized => state.maximize_request(surface.clone()),
                        handle::Request::UnsetMaximized => state.unmaximize_request(surface.clone()),
                        handle::Request::SetFullscreen { output } => state.fullscreen_request(surface.clone(), output),
                        handle::Request::UnsetFullscreen => state.unfullscreen_request(surface.clone()),
                        _ => unreachable!(),
                    },
                    #[cfg(feature = "xwayland")]
                    WindowSurface::X11(surface) => {
                        use smithay::xwayland::xwm::XwmHandler;
                        let id = state.xwm.as_ref().map(|xwm| xwm.id());
                        if let Some(id) = id {
                            match request {
                                handle::Request::SetMaximized => XwmHandler::maximize_request(state, id, surface.clone()),
                                handle::Request::UnsetMaximized => XwmHandler::unmaximize_request(state, id, surface.clone()),
                                handle::Request::SetFullscreen { .. } => XwmHandler::fullscreen_request(state, id, surface.clone()),
                                handle::Request::UnsetFullscreen => XwmHandler::unfullscreen_request(state, id, surface.clone()),
                                _ => unreachable!(),
                            }
                        }
                    }
                }
            }
            _ => {}
        }
    }
}
