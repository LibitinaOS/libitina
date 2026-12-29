use smithay::{
    desktop::Space,
    output::WeakOutput,
    utils::{IsAlive, SERIAL_COUNTER},
};

use crate::{dreemurrState, focus::KeyboardFocusTarget, state::Backend};

use super::{FullscreenSurface, WindowElement};

#[derive(Debug, Default)]
struct Workspace {
    space: Space<WindowElement>,
    fullscreen: Vec<(WeakOutput, WindowElement)>,
    focus: Option<WindowElement>,
}

#[derive(Debug)]
pub(crate) struct Workspaces {
    active: usize,
    numbered: bool,
    desktops: Vec<Workspace>,
}

impl Workspaces {
    pub(crate) fn new() -> Self {
        let count = std::env::var("DREEMURR_WORKSPACES")
            .ok()
            .and_then(|value| value.parse::<usize>().ok())
            .filter(|count| (1..=9).contains(count));
        Self {
            active: 0,
            numbered: count.is_some(),
            desktops: (0..count.unwrap_or(1)).map(|_| Workspace::default()).collect(),
        }
    }

    pub(crate) fn active(&self) -> usize {
        self.active
    }

    pub(crate) fn count(&self) -> usize {
        self.desktops.len()
    }

    pub(crate) fn binding_count(&self) -> Option<usize> {
        self.numbered.then_some(self.count())
    }

    pub(super) fn hidden_spaces(&mut self) -> impl Iterator<Item = &mut Space<WindowElement>> {
        self.desktops.iter_mut().map(|workspace| &mut workspace.space)
    }
}

impl<B: Backend> dreemurrState<B> {
    pub(crate) fn switch_workspace(&mut self, index: usize) {
        if index >= self.workspaces.count() || index == self.workspaces.active()
            || self.pointer.is_grabbed()
            || self.seat.get_touch().is_some_and(|touch| touch.is_grabbed())
        {
            return;
        }
        let Some(keyboard) = self.seat.get_keyboard().filter(|keyboard| !keyboard.is_grabbed()) else {
            return;
        };
        let focus = match keyboard.current_focus() {
            Some(KeyboardFocusTarget::Window(window)) => Some(WindowElement(window)),
            _ => None,
        };
        let serial = SERIAL_COUNTER.next_serial();
        keyboard.set_focus(self, None, serial);
        let outputs: Vec<_> = self.space.outputs().filter_map(|output| {
            Some((output.clone(), self.space.output_geometry(output)?.loc))
        }).collect();

        let outgoing = &mut self.workspaces.desktops[self.workspaces.active];
        outgoing.focus = focus;
        outgoing.fullscreen.clear();
        for (output, _) in &outputs {
            if let Some(window) = output.user_data().get::<FullscreenSurface>().and_then(FullscreenSurface::clear) {
                outgoing.fullscreen.push((output.downgrade(), window));
            }
            self.space.unmap_output(output);
        }
        self.space.refresh();
        outgoing.space = std::mem::take(&mut self.space);

        self.workspaces.active = index;
        let incoming = &mut self.workspaces.desktops[index];
        self.space = std::mem::take(&mut incoming.space);
        for (output, location) in &outputs {
            self.space.map_output(output, *location);
        }
        for (output, window) in incoming.fullscreen.drain(..) {
            if let Some(output) = output.upgrade()
                && outputs.iter().any(|(current, _)| current == &output)
                && window.alive()
                && self.space.element_location(&window).is_some()
            {
                output.user_data().insert_if_missing(FullscreenSurface::default);
                output.user_data().get::<FullscreenSurface>().unwrap().set(window);
            }
        }
        self.space.refresh();
        if let Some(window) = incoming.focus.take()
            .filter(|window| window.alive() && self.space.element_location(window).is_some())
        {
            self.focus_window(&window, serial);
        }
        let location = self.pointer.current_location();
        let target = self.surface_under(location);
        let pointer = self.pointer.clone();
        pointer.motion(self, target, &smithay::input::pointer::MotionEvent {
            location,
            serial,
            time: smithay::backend::input::InputTime::now(),
        });
        pointer.frame(self);
    }
}
