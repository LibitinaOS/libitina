use std::cell::RefCell;

use smithay::{
    desktop::{WindowSurface, layer_map_for_output},
    input::{
        pointer::{
            AxisFrame, ButtonEvent, CursorIcon, CursorImageStatus, Focus, GestureHoldBeginEvent, GestureHoldEndEvent, GesturePinchBeginEvent,
            GesturePinchEndEvent, GesturePinchUpdateEvent, GestureSwipeBeginEvent, GestureSwipeEndEvent,
            GestureSwipeUpdateEvent, GrabStartData as PointerGrabStartData, MotionEvent, PointerGrab,
            PointerInnerHandle, RelativeMotionEvent,
        },
        touch::{GrabStartData as TouchGrabStartData, TouchGrab},
        Seat,
    },
    reexports::wayland_protocols::xdg::shell::server::xdg_toplevel,
    utils::{IsAlive, Logical, Point, Rectangle, Serial, Size},
    wayland::{compositor::with_states, shell::xdg::SurfaceCachedState},
};
#[cfg(feature = "xwayland")]
use smithay::xwayland::xwm::ResizeEdge as X11ResizeEdge;

use super::{SurfaceData, WindowElement};
use crate::{
    focus::PointerFocusTarget,
    state::{dreemurrState, Backend},
};

impl<B: Backend> dreemurrState<B> {
    fn begin_resize(&mut self, window: &WindowElement, edges: ResizeEdge) -> Option<ResizeData> {
        let edges = edges & window.resizable_edges();
        if edges.is_empty() {
            return None;
        }
        let resize = ResizeData {
            edges,
            initial_window_location: self.space.element_location(window)?,
            initial_window_size: window.0.geometry().size,
        };
        let surface = window.wl_surface()?;
        with_states(&surface, |states| {
            states.data_map.insert_if_missing(|| RefCell::new(SurfaceData::default()));
            states.data_map.get::<RefCell<SurfaceData>>().unwrap().borrow_mut().resize_state =
                ResizeState::Resizing(resize);
        });
        if let Some(toplevel) = window.0.toplevel() {
            toplevel.with_pending_state(|state| {
                state.states.set(xdg_toplevel::State::Resizing);
            });
            toplevel.send_pending_configure();
        }
        Some(resize)
    }

    pub(super) fn start_pointer_resize(
        &mut self, window: WindowElement, seat: &Seat<Self>, serial: Serial, edges: ResizeEdge,
    ) {
        let Some(pointer) = seat.get_pointer().filter(|pointer| pointer.has_grab(serial)) else {
            return;
        };
        let Some(start_data) = pointer.grab_start_data() else {
            return;
        };
        let Some(resize) = self.begin_resize(&window, edges) else {
            return;
        };
        let from_border = matches!(start_data.focus, Some((PointerFocusTarget::SSD(_), _)));
        let grab = PointerResizeSurfaceGrab {
            start_data,
            window,
            edges: resize.edges,
            initial_window_location: resize.initial_window_location,
            initial_window_size: resize.initial_window_size,
            last_window_size: resize.initial_window_size,
        };
        pointer.set_grab(self, grab, serial, Focus::Clear);
        if from_border {
            self.cursor_status = CursorImageStatus::Named(resize.edges.cursor());
        }
    }

    pub(super) fn start_touch_resize(
        &mut self, window: WindowElement, seat: &Seat<Self>, serial: Serial, edges: ResizeEdge,
    ) {
        let Some(touch) = seat.get_touch().filter(|touch| touch.has_grab(serial)) else {
            return;
        };
        let Some(start_data) = touch.grab_start_data() else {
            return;
        };
        let Some(resize) = self.begin_resize(&window, edges) else {
            return;
        };
        let grab = TouchResizeSurfaceGrab {
            start_data,
            window,
            edges: resize.edges,
            initial_window_location: resize.initial_window_location,
            initial_window_size: resize.initial_window_size,
            last_window_size: resize.initial_window_size,
        };
        touch.set_grab(self, grab, serial);
    }

    fn snap_window(&mut self, window: &WindowElement, point: Point<f64, Logical>) {
        use smithay::wayland::shell::xdg::XdgShellHandler;

        let Some(output) = self.space.output_under(point).next().cloned().or_else(|| {
            self.space.outputs().find(|output| {
                self.space.output_geometry(output).is_some_and(|geometry| {
                    let left = f64::from(geometry.loc.x);
                    let top = f64::from(geometry.loc.y);
                    point.x >= left && point.x <= left + f64::from(geometry.size.w)
                        && point.y >= top && point.y <= top + f64::from(geometry.size.h)
                })
            }).cloned()
        }) else { return };
        let Some(output_geo) = self.space.output_geometry(&output) else { return };
        let edge = 12.0;
        let top = point.y <= f64::from(output_geo.loc.y) + edge;
        let left = point.x <= f64::from(output_geo.loc.x) + edge;
        let right = point.x >= f64::from(output_geo.loc.x + output_geo.size.w) - edge;
        if !top && !left && !right { return; }
        if top {
            match window.0.underlying_surface() {
                WindowSurface::Wayland(surface) => self.maximize_request(surface.clone()),
                #[cfg(feature = "xwayland")]
                WindowSurface::X11(surface) => self.maximize_request_x11(surface),
            }
            return;
        }
        let Some(location) = self.space.element_location(window) else { return };
        let geometry = window.0.geometry();
        let restore = window.user_data().get::<SnapRestore>();
        if restore.is_none() {
            window.user_data().insert_if_missing(|| SnapRestore(RefCell::new(None)));
        }
        let restore = window.user_data().get::<SnapRestore>().unwrap();
        if restore.0.borrow().is_none() {
            *restore.0.borrow_mut() = Some(Rectangle::new(location, geometry.size));
        }
        let zone = layer_map_for_output(&output).non_exclusive_zone();
        let mut target = Rectangle::new(output_geo.loc + zone.loc, zone.size);
        let align_bottom = zone.loc.y == 0
            && zone.size.h < output_geo.size.h;
        let half = target.size.w / 2;
        if right { target.loc.x += half; target.size.w -= half; } else { target.size.w = half; }
        if window.decoration_state().is_ssd {
            target.size.h = (target.size.h - super::ssd::HEADER_BAR_HEIGHT).max(1);
        }
        window.user_data().insert_if_missing(SnapTarget::default);
        *window.user_data().get::<SnapTarget>().unwrap().0.borrow_mut() =
            Some((target, right, align_bottom));
        match window.0.underlying_surface() {
            WindowSurface::Wayland(surface) => {
                surface.with_pending_state(|state| { state.size = Some(target.size); });
                surface.send_configure();
            }
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(surface) => { let _ = surface.configure(target); }
        }
        self.space.map_element(window.clone(), target.loc, false);
    }

    pub(super) fn restore_snapped(&mut self, window: &WindowElement, point: Point<f64, Logical>) -> Option<Point<i32, Logical>> {
        let saved = window.user_data().get::<SnapRestore>()?.0.borrow_mut().take()?;
        if let Some(target) = window.user_data().get::<SnapTarget>() {
            target.0.borrow_mut().take();
        }
        let current = self.space.element_location(window)?;
        let width = window.0.geometry().size.w.max(1) as f64;
        let fraction = ((point.x - f64::from(current.x)) / width).clamp(0.0, 1.0);
        let location = (point.x as i32 - (fraction * f64::from(saved.size.w)) as i32, current.y).into();
        match window.0.underlying_surface() {
            WindowSurface::Wayland(surface) => {
                surface.with_pending_state(|state| state.size = Some(saved.size));
                surface.send_configure();
            }
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(surface) => { let _ = surface.configure(Rectangle::new(location, saved.size)); }
        }
        self.space.map_element(window.clone(), location, false);
        Some(location)
    }

    fn queue_move(&mut self, window: &WindowElement, location: Point<i32, Logical>) {
        if let Some((_, pending)) = self.pending_moves.iter_mut().find(|(candidate, _)| candidate == window) {
            *pending = location;
        } else {
            self.pending_moves.push((window.clone(), location));
        }
    }

    fn apply_move(space: &mut smithay::desktop::Space<WindowElement>, window: &WindowElement, location: Point<i32, Logical>) -> bool {
        if window.alive()
            && space.element_location(window).is_some_and(|previous| previous != location)
        {
            space.map_element(window.clone(), location, false);
            true
        } else {
            false
        }
    }

    fn finish_move(&mut self, window: &WindowElement) {
        if let Some(index) = self.pending_moves.iter().position(|(candidate, _)| candidate == window) {
            let (_, location) = self.pending_moves.swap_remove(index);
            Self::apply_move(&mut self.space, window, location);
        }
    }

    fn queue_resize(&mut self, window: &WindowElement, size: Size<i32, Logical>) {
        if let Some((_, pending)) = self.pending_resizes.iter_mut().find(|(candidate, _)| candidate == window) {
            *pending = size;
        } else {
            self.pending_resizes.push((window.clone(), size));
        }
    }

    fn discard_pending_resize(&mut self, window: &WindowElement) {
        self.pending_resizes.retain(|(candidate, _)| candidate != window);
    }

    pub(crate) fn apply_pending_window_geometry(&mut self) {
        let mut moved = false;
        for (window, location) in self.pending_moves.drain(..) {
            moved |= Self::apply_move(&mut self.space, &window, location);
        }
        if moved {
            self.space.refresh();
        }

        for (window, size) in self.pending_resizes.drain(..) {
            if !window.alive() {
                continue;
            }
            let Some(location) = self.space.element_location(&window) else {
                continue;
            };
            match window.0.underlying_surface() {
                WindowSurface::Wayland(surface) => {
                    surface.with_pending_state(|state| {
                        state.states.set(xdg_toplevel::State::Resizing);
                        state.size = Some(size);
                    });
                    surface.send_pending_configure();
                }
                #[cfg(feature = "xwayland")]
                WindowSurface::X11(surface) => {
                    let _ = surface.configure_with_sync(Rectangle::new(location, size), None);
                }
            }
            #[cfg(not(feature = "xwayland"))]
            let _ = location;
        }
    }
}

struct SnapRestore(RefCell<Option<Rectangle<i32, Logical>>>);

impl WindowElement {
    pub(super) fn is_snapped(&self) -> bool {
        self.user_data().get::<SnapTarget>()
            .is_some_and(|target| target.0.borrow().is_some())
    }
}

#[derive(Default)]
pub(super) struct SnapTarget(RefCell<Option<(Rectangle<i32, Logical>, bool, bool)>>);

pub(super) fn align_snapped_window(
    space: &mut smithay::desktop::Space<WindowElement>, window: &WindowElement,
) {
    let Some((target, align_right, align_bottom)) = window.user_data()
        .get::<SnapTarget>().and_then(|state| *state.0.borrow()) else { return };
    let Some(mut location) = space.element_location(window) else { return };
    let size = window.0.geometry().size;
    if size.w <= 0 || size.h <= 0 || size.w > target.size.w || size.h > target.size.h {
        return;
    }
    let old = location;
    location.x = target.loc.x + if align_right { target.size.w - size.w } else { 0 };
    location.y = target.loc.y + if align_bottom { target.size.h - size.h } else { 0 };
    if old != location {
        space.map_element(window.clone(), location, false);
    }
}

pub struct PointerMoveSurfaceGrab<BackendData: Backend + 'static> {
    pub start_data: PointerGrabStartData<dreemurrState<BackendData>>,
    pub window: WindowElement,
    pub initial_window_location: Point<i32, Logical>,
}

impl<BackendData: Backend> PointerGrab<dreemurrState<BackendData>> for PointerMoveSurfaceGrab<BackendData> {
    fn motion(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        _focus: Option<(PointerFocusTarget, Point<f64, Logical>)>,
        event: &MotionEvent,
    ) {
        // While the grab is active, no client has pointer focus
        handle.motion(data, None, event);

        let delta = event.location - self.start_data.location;
        let new_location = self.initial_window_location.to_f64() + delta;

        data.queue_move(&self.window, new_location.to_i32_round());
    }

    fn relative_motion(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        focus: Option<(PointerFocusTarget, Point<f64, Logical>)>,
        event: &RelativeMotionEvent,
    ) {
        handle.relative_motion(data, focus, event);
    }

    fn button(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &ButtonEvent,
    ) {
        handle.button(data, event);
        if handle.current_pressed().is_empty() {
            // No more buttons are pressed, release the grab.
            let location = handle.current_location();
            handle.unset_grab(self, data, event.serial, event.time, true);
            data.snap_window(&self.window, location);
        }
    }

    fn axis(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        details: AxisFrame,
    ) {
        handle.axis(data, details)
    }

    fn frame(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
    ) {
        handle.frame(data);
    }

    fn gesture_swipe_begin(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GestureSwipeBeginEvent,
    ) {
        handle.gesture_swipe_begin(data, event);
    }

    fn gesture_swipe_update(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GestureSwipeUpdateEvent,
    ) {
        handle.gesture_swipe_update(data, event);
    }

    fn gesture_swipe_end(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GestureSwipeEndEvent,
    ) {
        handle.gesture_swipe_end(data, event);
    }

    fn gesture_pinch_begin(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GesturePinchBeginEvent,
    ) {
        handle.gesture_pinch_begin(data, event);
    }

    fn gesture_pinch_update(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GesturePinchUpdateEvent,
    ) {
        handle.gesture_pinch_update(data, event);
    }

    fn gesture_pinch_end(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GesturePinchEndEvent,
    ) {
        handle.gesture_pinch_end(data, event);
    }

    fn gesture_hold_begin(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GestureHoldBeginEvent,
    ) {
        handle.gesture_hold_begin(data, event);
    }

    fn gesture_hold_end(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GestureHoldEndEvent,
    ) {
        handle.gesture_hold_end(data, event);
    }

    fn start_data(&self) -> &PointerGrabStartData<dreemurrState<BackendData>> {
        &self.start_data
    }

    fn unset(&mut self, data: &mut dreemurrState<BackendData>) {
        data.finish_move(&self.window);
    }
}

pub struct TouchMoveSurfaceGrab<BackendData: Backend + 'static> {
    pub start_data: TouchGrabStartData<dreemurrState<BackendData>>,
    pub window: WindowElement,
    pub initial_window_location: Point<i32, Logical>,
}

impl<BackendData: Backend> TouchGrab<dreemurrState<BackendData>> for TouchMoveSurfaceGrab<BackendData> {
    fn down(
        &mut self,
        _data: &mut dreemurrState<BackendData>,
        _handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
        _focus: Option<(
            <dreemurrState<BackendData> as smithay::input::SeatHandler>::TouchFocus,
            Point<f64, Logical>,
        )>,
        _event: &smithay::input::touch::DownEvent,
    ) {
    }

    fn up(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
        event: &smithay::input::touch::UpEvent,
    ) {
        if event.slot != self.start_data.slot {
            return;
        }

        handle.up(data, event);
        handle.unset_grab(self, data);
    }

    fn motion(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        _handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
        _focus: Option<(
            <dreemurrState<BackendData> as smithay::input::SeatHandler>::TouchFocus,
            Point<f64, Logical>,
        )>,
        event: &smithay::input::touch::MotionEvent,
    ) {
        if event.slot != self.start_data.slot {
            return;
        }

        let delta = event.location - self.start_data.location;
        let new_location = self.initial_window_location.to_f64() + delta;
        data.queue_move(&self.window, new_location.to_i32_round());
    }

    fn frame(
        &mut self,
        _data: &mut dreemurrState<BackendData>,
        _handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
    ) {
    }

    fn cancel(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
    ) {
        handle.cancel(data);
        handle.unset_grab(self, data);
    }

    fn shape(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
        event: &smithay::input::touch::ShapeEvent,
    ) {
        handle.shape(data, event);
    }

    fn orientation(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
        event: &smithay::input::touch::OrientationEvent,
    ) {
        handle.orientation(data, event);
    }

    fn start_data(&self) -> &smithay::input::touch::GrabStartData<dreemurrState<BackendData>> {
        &self.start_data
    }

    fn unset(&mut self, data: &mut dreemurrState<BackendData>) {
        data.finish_move(&self.window);
    }
}

bitflags::bitflags! {
    #[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
    pub struct ResizeEdge: u32 {
        const NONE = 0;
        const TOP = 1;
        const BOTTOM = 2;
        const LEFT = 4;
        const TOP_LEFT = 5;
        const BOTTOM_LEFT = 6;
        const RIGHT = 8;
        const TOP_RIGHT = 9;
        const BOTTOM_RIGHT = 10;
    }
}

impl ResizeEdge {
    pub(super) fn cursor(self) -> CursorIcon {
        match self {
            Self::TOP => CursorIcon::NResize,
            Self::BOTTOM => CursorIcon::SResize,
            Self::LEFT => CursorIcon::WResize,
            Self::RIGHT => CursorIcon::EResize,
            Self::TOP_LEFT => CursorIcon::NwResize,
            Self::TOP_RIGHT => CursorIcon::NeResize,
            Self::BOTTOM_LEFT => CursorIcon::SwResize,
            Self::BOTTOM_RIGHT => CursorIcon::SeResize,
            _ => CursorIcon::Default,
        }
    }
}

impl WindowElement {
    fn resize_limits(&self) -> (Size<i32, Logical>, Size<i32, Logical>) {
        match self.0.underlying_surface() {
            WindowSurface::Wayland(surface) => with_states(surface.wl_surface(), |states| {
                let mut cache = states.cached_state.get::<SurfaceCachedState>();
                let current = cache.current();
                (current.min_size, current.max_size)
            }),
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(surface) => (
                surface.min_size().unwrap_or_default(),
                surface.max_size().unwrap_or_default(),
            ),
        }
    }

    pub(super) fn resizable_edges(&self) -> ResizeEdge {
        if !self.round_corners() && !self.is_snapped() {
            return ResizeEdge::NONE;
        }
        let (min, max) = self.resize_limits();
        let mut edges = ResizeEdge::all();
        if max.w > 0 && max.w <= min.w {
            edges.remove(ResizeEdge::LEFT | ResizeEdge::RIGHT);
        }
        if max.h > 0 && max.h <= min.h {
            edges.remove(ResizeEdge::TOP | ResizeEdge::BOTTOM);
        }
        edges
    }
}

impl From<xdg_toplevel::ResizeEdge> for ResizeEdge {
    #[inline]
    fn from(x: xdg_toplevel::ResizeEdge) -> Self {
        Self::from_bits(x as u32).unwrap()
    }
}

impl From<ResizeEdge> for xdg_toplevel::ResizeEdge {
    #[inline]
    fn from(x: ResizeEdge) -> Self {
        Self::try_from(x.bits()).unwrap()
    }
}

#[cfg(feature = "xwayland")]
impl From<X11ResizeEdge> for ResizeEdge {
    #[inline]
    fn from(edge: X11ResizeEdge) -> Self {
        match edge {
            X11ResizeEdge::Bottom => ResizeEdge::BOTTOM,
            X11ResizeEdge::BottomLeft => ResizeEdge::BOTTOM_LEFT,
            X11ResizeEdge::BottomRight => ResizeEdge::BOTTOM_RIGHT,
            X11ResizeEdge::Left => ResizeEdge::LEFT,
            X11ResizeEdge::Right => ResizeEdge::RIGHT,
            X11ResizeEdge::Top => ResizeEdge::TOP,
            X11ResizeEdge::TopLeft => ResizeEdge::TOP_LEFT,
            X11ResizeEdge::TopRight => ResizeEdge::TOP_RIGHT,
        }
    }
}

/// Information about the resize operation.
#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub struct ResizeData {
    /// The edges the surface is being resized with.
    pub edges: ResizeEdge,
    /// The initial window location.
    pub initial_window_location: Point<i32, Logical>,
    /// The initial window size (geometry width and height).
    pub initial_window_size: Size<i32, Logical>,
}




/// State of the resize operation.
#[derive(Debug, Clone, Copy, Eq, PartialEq, Default)]
pub enum ResizeState {
    /// The surface is not being resized.
    #[default]
    NotResizing,
    /// The surface is currently being resized.
    Resizing(ResizeData),
    /// The resize has finished, and the surface needs to ack the final configure.
    WaitingForFinalAck(ResizeData, Serial),
    /// The resize has finished, and the surface needs to commit its final state.
    WaitingForCommit(ResizeData),
}

pub struct PointerResizeSurfaceGrab<BackendData: Backend + 'static> {
    pub start_data: PointerGrabStartData<dreemurrState<BackendData>>,
    pub window: WindowElement,
    pub edges: ResizeEdge,
    pub initial_window_location: Point<i32, Logical>,
    pub initial_window_size: Size<i32, Logical>,
    pub last_window_size: Size<i32, Logical>,
}

impl<BackendData: Backend> PointerGrab<dreemurrState<BackendData>> for PointerResizeSurfaceGrab<BackendData> {
    fn motion(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        _focus: Option<(PointerFocusTarget, Point<f64, Logical>)>,
        event: &MotionEvent,
    ) {
        // While the grab is active, no client has pointer focus
        handle.motion(data, None, event);

        // It is impossible to get `min_size` and `max_size` of dead toplevel, so we return early.
        if !self.window.alive() {
            handle.unset_grab(self, data, event.serial, event.time, true);
            return;
        }

        let (mut dx, mut dy) = (event.location - self.start_data.location).into();

        let mut new_window_width = self.initial_window_size.w;
        let mut new_window_height = self.initial_window_size.h;

        let left_right = ResizeEdge::LEFT | ResizeEdge::RIGHT;
        let top_bottom = ResizeEdge::TOP | ResizeEdge::BOTTOM;

        if self.edges.intersects(left_right) {
            if self.edges.intersects(ResizeEdge::LEFT) {
                dx = -dx;
            }

            new_window_width = (self.initial_window_size.w as f64 + dx).round() as i32;
        }

        if self.edges.intersects(top_bottom) {
            if self.edges.intersects(ResizeEdge::TOP) {
                dy = -dy;
            }

            new_window_height = (self.initial_window_size.h as f64 + dy).round() as i32;
        }

        let (min_size, max_size) = self.window.resize_limits();

        let min_width = min_size.w.max(1);
        let min_height = min_size.h.max(1);
        let max_width = if max_size.w == 0 { i32::MAX } else { max_size.w };
        let max_height = if max_size.h == 0 { i32::MAX } else { max_size.h };

        new_window_width = new_window_width.max(min_width).min(max_width);
        new_window_height = new_window_height.max(min_height).min(max_height);

        let size = (new_window_width, new_window_height).into();
        if size != self.last_window_size {
            self.last_window_size = size;
            data.queue_resize(&self.window, size);
        }
    }

    fn relative_motion(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        focus: Option<(PointerFocusTarget, Point<f64, Logical>)>,
        event: &RelativeMotionEvent,
    ) {
        handle.relative_motion(data, focus, event);
    }

    fn button(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &ButtonEvent,
    ) {
        handle.button(data, event);
        if handle.current_pressed().is_empty() {
            // No more buttons are pressed, release the grab.
            handle.unset_grab(self, data, event.serial, event.time, true);

            // If toplevel is dead, we can't resize it, so we return early.
            if !self.window.alive() || data.space.element_location(&self.window).is_none() {
                return;
            }

            match &self.window.0.underlying_surface() {
                WindowSurface::Wayland(xdg) => {
                    xdg.with_pending_state(|state| {
                        state.states.unset(xdg_toplevel::State::Resizing);
                        state.size = Some(self.last_window_size);
                    });
                    let serial = xdg.send_configure();

                    with_states(&self.window.wl_surface().unwrap(), |states| {
                        let mut data = states
                            .data_map
                            .get::<RefCell<SurfaceData>>()
                            .unwrap()
                            .borrow_mut();
                        if let ResizeState::Resizing(resize_data) = data.resize_state {
                            data.resize_state = ResizeState::WaitingForFinalAck(resize_data, serial);
                        } else {
                            panic!("invalid resize state: {:?}", data.resize_state);
                        }
                    });
                }
                #[cfg(feature = "xwayland")]
                WindowSurface::X11(x11) => {
                    let mut location = data.space.element_location(&self.window).unwrap();
                    if self.edges.intersects(ResizeEdge::TOP_LEFT) {
                        let geometry = self.window.0.geometry();

                        if self.edges.intersects(ResizeEdge::LEFT) {
                            location.x = self.initial_window_location.x
                                + (self.initial_window_size.w - geometry.size.w);
                        }
                        if self.edges.intersects(ResizeEdge::TOP) {
                            location.y = self.initial_window_location.y
                                + (self.initial_window_size.h - geometry.size.h);
                        }

                        data.space.map_element(self.window.clone(), location, false);
                    }
                    x11.configure_with_sync(Rectangle::new(location, self.last_window_size), None)
                        .unwrap();

                    let Some(surface) = self.window.wl_surface() else {
                        // X11 Window got unmapped, abort
                        return;
                    };
                    with_states(&surface, |states| {
                        let mut data = states
                            .data_map
                            .get::<RefCell<SurfaceData>>()
                            .unwrap()
                            .borrow_mut();
                        if let ResizeState::Resizing(resize_data) = data.resize_state {
                            data.resize_state = ResizeState::WaitingForCommit(resize_data);
                        } else {
                            panic!("invalid resize state: {:?}", data.resize_state);
                        }
                    });
                }
            }
        }
    }

    fn axis(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        details: AxisFrame,
    ) {
        handle.axis(data, details)
    }

    fn frame(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
    ) {
        handle.frame(data);
    }

    fn gesture_swipe_begin(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GestureSwipeBeginEvent,
    ) {
        handle.gesture_swipe_begin(data, event);
    }

    fn gesture_swipe_update(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GestureSwipeUpdateEvent,
    ) {
        handle.gesture_swipe_update(data, event);
    }

    fn gesture_swipe_end(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GestureSwipeEndEvent,
    ) {
        handle.gesture_swipe_end(data, event);
    }

    fn gesture_pinch_begin(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GesturePinchBeginEvent,
    ) {
        handle.gesture_pinch_begin(data, event);
    }

    fn gesture_pinch_update(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GesturePinchUpdateEvent,
    ) {
        handle.gesture_pinch_update(data, event);
    }

    fn gesture_pinch_end(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GesturePinchEndEvent,
    ) {
        handle.gesture_pinch_end(data, event);
    }

    fn gesture_hold_begin(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GestureHoldBeginEvent,
    ) {
        handle.gesture_hold_begin(data, event);
    }

    fn gesture_hold_end(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut PointerInnerHandle<'_, dreemurrState<BackendData>>,
        event: &GestureHoldEndEvent,
    ) {
        handle.gesture_hold_end(data, event);
    }

    fn start_data(&self) -> &PointerGrabStartData<dreemurrState<BackendData>> {
        &self.start_data
    }

    fn unset(&mut self, data: &mut dreemurrState<BackendData>) {
        data.discard_pending_resize(&self.window);
        if matches!(self.start_data.focus, Some((PointerFocusTarget::SSD(_), _))) {
            data.cursor_status = CursorImageStatus::default_named();
        }
    }
}

pub struct TouchResizeSurfaceGrab<BackendData: Backend + 'static> {
    pub start_data: TouchGrabStartData<dreemurrState<BackendData>>,
    pub window: WindowElement,
    pub edges: ResizeEdge,
    pub initial_window_location: Point<i32, Logical>,
    pub initial_window_size: Size<i32, Logical>,
    pub last_window_size: Size<i32, Logical>,
}

impl<BackendData: Backend> TouchGrab<dreemurrState<BackendData>> for TouchResizeSurfaceGrab<BackendData> {
    fn down(
        &mut self,
        _data: &mut dreemurrState<BackendData>,
        _handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
        _focus: Option<(
            <dreemurrState<BackendData> as smithay::input::SeatHandler>::TouchFocus,
            Point<f64, Logical>,
        )>,
        _event: &smithay::input::touch::DownEvent,
    ) {
    }

    fn up(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
        event: &smithay::input::touch::UpEvent,
    ) {
        if event.slot != self.start_data.slot {
            return;
        }
        handle.unset_grab(self, data);

        // If toplevel is dead, we can't resize it, so we return early.
        if !self.window.alive() || data.space.element_location(&self.window).is_none() {
            return;
        }

        match self.window.0.underlying_surface() {
            WindowSurface::Wayland(xdg) => {
                xdg.with_pending_state(|state| {
                    state.states.unset(xdg_toplevel::State::Resizing);
                    state.size = Some(self.last_window_size);
                });
                let serial = xdg.send_configure();

                with_states(&self.window.wl_surface().unwrap(), |states| {
                    let mut data = states
                        .data_map
                        .get::<RefCell<SurfaceData>>()
                        .unwrap()
                        .borrow_mut();
                    if let ResizeState::Resizing(resize_data) = data.resize_state {
                        data.resize_state = ResizeState::WaitingForFinalAck(resize_data, serial);
                    } else {
                        panic!("invalid resize state: {:?}", data.resize_state);
                    }
                });
            }
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(x11) => {
                let mut location = data.space.element_location(&self.window).unwrap();
                if self.edges.intersects(ResizeEdge::TOP_LEFT) {
                    let geometry = self.window.0.geometry();

                    if self.edges.intersects(ResizeEdge::LEFT) {
                        location.x =
                            self.initial_window_location.x + (self.initial_window_size.w - geometry.size.w);
                    }
                    if self.edges.intersects(ResizeEdge::TOP) {
                        location.y =
                            self.initial_window_location.y + (self.initial_window_size.h - geometry.size.h);
                    }

                    data.space.map_element(self.window.clone(), location, false);
                }
                x11.configure_with_sync(Rectangle::new(location, self.last_window_size), None)
                    .unwrap();

                let Some(surface) = self.window.wl_surface() else {
                    // X11 Window got unmapped, abort
                    return;
                };
                with_states(&surface, |states| {
                    let mut data = states
                        .data_map
                        .get::<RefCell<SurfaceData>>()
                        .unwrap()
                        .borrow_mut();
                    if let ResizeState::Resizing(resize_data) = data.resize_state {
                        data.resize_state = ResizeState::WaitingForCommit(resize_data);
                    } else {
                        panic!("invalid resize state: {:?}", data.resize_state);
                    }
                });
            }
        }
    }

    fn motion(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
        _focus: Option<(
            <dreemurrState<BackendData> as smithay::input::SeatHandler>::TouchFocus,
            Point<f64, Logical>,
        )>,
        event: &smithay::input::touch::MotionEvent,
    ) {
        if event.slot != self.start_data.slot {
            return;
        }

        // It is impossible to get `min_size` and `max_size` of dead toplevel, so we return early.
        if !self.window.alive() {
            handle.unset_grab(self, data);
            return;
        }

        let (mut dx, mut dy) = (event.location - self.start_data.location).into();

        let mut new_window_width = self.initial_window_size.w;
        let mut new_window_height = self.initial_window_size.h;

        let left_right = ResizeEdge::LEFT | ResizeEdge::RIGHT;
        let top_bottom = ResizeEdge::TOP | ResizeEdge::BOTTOM;

        if self.edges.intersects(left_right) {
            if self.edges.intersects(ResizeEdge::LEFT) {
                dx = -dx;
            }

            new_window_width = (self.initial_window_size.w as f64 + dx).round() as i32;
        }

        if self.edges.intersects(top_bottom) {
            if self.edges.intersects(ResizeEdge::TOP) {
                dy = -dy;
            }

            new_window_height = (self.initial_window_size.h as f64 + dy).round() as i32;
        }

        let (min_size, max_size) = self.window.resize_limits();

        let min_width = min_size.w.max(1);
        let min_height = min_size.h.max(1);
        let max_width = if max_size.w == 0 { i32::MAX } else { max_size.w };
        let max_height = if max_size.h == 0 { i32::MAX } else { max_size.h };

        new_window_width = new_window_width.max(min_width).min(max_width);
        new_window_height = new_window_height.max(min_height).min(max_height);

        let size = (new_window_width, new_window_height).into();
        if size != self.last_window_size {
            self.last_window_size = size;
            data.queue_resize(&self.window, size);
        }
    }

    fn frame(
        &mut self,
        _data: &mut dreemurrState<BackendData>,
        _handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
    ) {
    }

    fn cancel(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
    ) {
        handle.cancel(data);
        handle.unset_grab(self, data);
    }

    fn shape(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
        event: &smithay::input::touch::ShapeEvent,
    ) {
        handle.shape(data, event);
    }

    fn orientation(
        &mut self,
        data: &mut dreemurrState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, dreemurrState<BackendData>>,
        event: &smithay::input::touch::OrientationEvent,
    ) {
        handle.orientation(data, event);
    }

    fn start_data(&self) -> &smithay::input::touch::GrabStartData<dreemurrState<BackendData>> {
        &self.start_data
    }

    fn unset(&mut self, data: &mut dreemurrState<BackendData>) {
        data.discard_pending_resize(&self.window);
    }
}
