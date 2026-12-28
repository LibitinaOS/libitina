use std::sync::{Arc, Mutex};

use crate::{dreemurrState, shell::WindowElement, state::Backend};
use smithay::{
    desktop::{Space, layer_map_for_output},
    output::{Mode, Output, Scale},
    reexports::{
        wayland_protocols_wlr::output_management::v1::server::{
            zwlr_output_configuration_head_v1::{self as config_head, ZwlrOutputConfigurationHeadV1},
            zwlr_output_configuration_v1::{self as config, ZwlrOutputConfigurationV1},
            zwlr_output_head_v1::{self as head, ZwlrOutputHeadV1},
            zwlr_output_manager_v1::{self as manager, ZwlrOutputManagerV1},
            zwlr_output_mode_v1::ZwlrOutputModeV1,
        },
        wayland_server::{
            Client, DataInit, Dispatch, DisplayHandle, GlobalDispatch, New, Resource, WEnum,
            protocol::wl_output,
        },
    },
    utils::{Logical, Point, Transform},
};

#[derive(Debug, Default)]
pub(crate) struct OutputManagement {
    serial: u32,
    snapshot: Vec<HeadState>,
    subscriptions: Vec<Subscription>,
}

#[derive(Debug)]
struct Subscription {
    manager: ZwlrOutputManagerV1,
    heads: Vec<AdvertisedHead>,
}

#[derive(Debug)]
struct AdvertisedHead {
    resource: ZwlrOutputHeadV1,
    mode: ZwlrOutputModeV1,
    state: HeadState,
}

#[derive(Debug, Clone, PartialEq)]
struct HeadState {
    output: Output,
    mode: Mode,
    position: Point<i32, Logical>,
    transform: Transform,
    scale: f64,
}

impl HeadState {
    fn send(&self, head: &ZwlrOutputHeadV1, mode: &ZwlrOutputModeV1) {
        head.enabled(1);
        head.current_mode(mode);
        head.position(self.position.x, self.position.y);
        head.transform(self.transform.into());
        head.scale(self.scale);
    }
}

impl OutputManagement {
    pub(crate) fn new<B: Backend + 'static>(display: &DisplayHandle) -> Self {
        display.create_global::<dreemurrState<B>, ZwlrOutputManagerV1, ()>(2, ());
        Self::default()
    }

    pub(crate) fn refresh<B: Backend + 'static>(&mut self, space: &Space<WindowElement>, display: &DisplayHandle) {
        let snapshot: Vec<_> = space.outputs().filter_map(|output| Some(HeadState {
            output: output.clone(),
            mode: output.current_mode()?,
            position: space.output_geometry(output)?.loc,
            transform: output.current_transform(),
            scale: output.current_scale().fractional_scale(),
        })).collect();
        let changed = self.snapshot != snapshot;
        if changed {
            self.serial = self.serial.wrapping_add(1);
            self.snapshot = snapshot;
        }
        self.subscriptions.retain(|subscription| subscription.manager.is_alive());
        for subscription in &mut self.subscriptions {
            if !changed { continue; }
            subscription.publish::<B>(display, &self.snapshot, self.serial);
        }
    }
}

impl Subscription {
    fn publish<B: Backend + 'static>(&mut self, display: &DisplayHandle, snapshot: &[HeadState], serial: u32) {
        let Some(client) = self.manager.client() else { return };
        let mut previous = std::mem::take(&mut self.heads);
        for state in snapshot {
            let advertised = if let Some(index) = previous.iter().position(|head| head.state.output == state.output) {
                let mut advertised = previous.swap_remove(index);
                if advertised.state.mode != state.mode {
                    let Ok(mode) = self.make_mode::<B>(display, &client, &advertised.resource, state) else { return };
                    advertised.mode.finished();
                    advertised.mode = mode;
                }
                if advertised.state != *state {
                    state.send(&advertised.resource, &advertised.mode);
                    advertised.state = state.clone();
                }
                advertised
            } else {
                let Ok(resource) = client.create_resource::<ZwlrOutputHeadV1, _, dreemurrState<B>>(
                    display, self.manager.version(), state.output.clone(),
                ) else { return };
                self.manager.head(&resource);
                resource.name(state.output.name());
                resource.description(state.output.description());
                let physical = state.output.physical_properties();
                if physical.size.w > 0 && physical.size.h > 0 {
                    resource.physical_size(physical.size.w, physical.size.h);
                }
                if resource.version() >= 2 {
                    resource.make(physical.make);
                    resource.model(physical.model);
                    if !physical.serial_number.is_empty() { resource.serial_number(physical.serial_number); }
                }
                let Ok(mode) = self.make_mode::<B>(display, &client, &resource, state) else { return };
                state.send(&resource, &mode);
                AdvertisedHead { resource, mode, state: state.clone() }
            };
            self.heads.push(advertised);
        }
        for head in previous {
            head.mode.finished();
            head.resource.finished();
        }
        self.manager.done(serial);
    }

    fn make_mode<B: Backend + 'static>(&self, display: &DisplayHandle, client: &Client, head: &ZwlrOutputHeadV1, state: &HeadState)
        -> Result<ZwlrOutputModeV1, smithay::reexports::wayland_server::backend::InvalidId>
    {
        let mode = client.create_resource::<ZwlrOutputModeV1, _, dreemurrState<B>>(
            display, self.manager.version(), head.clone(),
        )?;
        head.mode(&mode);
        mode.size(state.mode.size.w, state.mode.size.h);
        mode.refresh(state.mode.refresh);
        if state.output.preferred_mode() == Some(state.mode) { mode.preferred(); }
        Ok(mode)
    }
}

#[derive(Debug)]
pub(crate) struct Configuration {
    serial: u32,
    manager: ZwlrOutputManagerV1,
    inner: Mutex<ConfigurationState>,
}

#[derive(Debug, Default)]
struct ConfigurationState {
    used: bool,
    heads: Vec<(ZwlrOutputHeadV1, Option<Arc<Mutex<HeadChanges>>>)>,
}

#[derive(Debug, Default)]
struct HeadChanges {
    mode: Option<Mode>,
    position: Option<Point<i32, Logical>>,
    transform: Option<Transform>,
    scale: Option<f64>,
}

#[derive(Debug)]
pub(crate) struct ConfigurationHead {
    configuration: ZwlrOutputConfigurationV1,
    head: ZwlrOutputHeadV1,
    changes: Arc<Mutex<HeadChanges>>,
}

impl<B: Backend> GlobalDispatch<ZwlrOutputManagerV1, ()> for dreemurrState<B> {
    fn bind(state: &mut Self, display: &DisplayHandle, _: &Client, resource: New<ZwlrOutputManagerV1>, _: &(), init: &mut DataInit<'_, Self>) {
        state.output_management.refresh::<B>(&state.space, display);
        let manager = init.init(resource, ());
        let mut subscription = Subscription { manager, heads: Vec::new() };
        subscription.publish::<B>(display, &state.output_management.snapshot, state.output_management.serial);
        state.output_management.subscriptions.push(subscription);
    }

    fn can_view(client: Client, _: &()) -> bool { super::trusted(&client) }
}

impl<B: Backend> Dispatch<ZwlrOutputManagerV1, ()> for dreemurrState<B> {
    fn request(state: &mut Self, _: &Client, resource: &ZwlrOutputManagerV1, request: manager::Request, _: &(), _: &DisplayHandle, init: &mut DataInit<'_, Self>) {
        match request {
            manager::Request::Stop => {
                state.output_management.subscriptions.retain(|sub| &sub.manager != resource);
                resource.finished();
            }
            manager::Request::CreateConfiguration { id, serial } => {
                init.init(id, Configuration { serial, manager: resource.clone(), inner: Mutex::default() });
            }
            _ => {}
        }
    }
}

impl<B: Backend> Dispatch<ZwlrOutputConfigurationV1, Configuration> for dreemurrState<B> {
    fn request(state: &mut Self, _: &Client, resource: &ZwlrOutputConfigurationV1, request: config::Request, data: &Configuration, display: &DisplayHandle, init: &mut DataInit<'_, Self>) {
        let mut configuration = data.inner.lock().unwrap();
        if matches!(request, config::Request::Destroy) { return; }
        if configuration.used {
            resource.post_error(config::Error::AlreadyUsed, "configuration already submitted");
            return;
        }
        match request {
            config::Request::EnableHead { id, head } => {
                let changes = Arc::new(Mutex::new(HeadChanges::default()));
                init.init(id, ConfigurationHead { configuration: resource.clone(), head: head.clone(), changes: changes.clone() });
                configuration.add(resource, head, Some(changes));
            }
            config::Request::DisableHead { head } => configuration.add(resource, head, None),
            config::Request::Apply | config::Request::Test => {
                configuration.used = true;
                state.output_management.refresh::<B>(&state.space, display);
                let Some(subscription) = state.output_management.subscriptions.iter().find(|sub| sub.manager == data.manager)
                    .filter(|_| data.serial == state.output_management.serial) else {
                    resource.cancelled();
                    return;
                };
                if configuration.heads.len() != subscription.heads.len() || configuration.heads.iter().any(|(head, _)| {
                    !subscription.heads.iter().any(|advertised| &advertised.resource == head)
                }) {
                    resource.post_error(config::Error::UnconfiguredHead, "configure every advertised head exactly once");
                    return;
                }
                let mut updates = Vec::new();
                for (head, changes) in &configuration.heads {
                    let Some(changes) = changes else {
                        resource.failed();
                        return;
                    };
                    let output = head.data::<Output>().unwrap();
                    let changes = changes.lock().unwrap();
                    let mode = output.current_mode().unwrap();
                    let scale = changes.scale.unwrap_or_else(|| output.current_scale().fractional_scale());
                    let transform = changes.transform.unwrap_or_else(|| output.current_transform());
                    let position = changes.position.unwrap_or_else(|| state.space.output_geometry(output).unwrap().loc);
                    let size = transform.transform_size(mode.size).to_f64() / scale;
                    if changes.mode.is_some_and(|requested| requested != mode)
                        || scale.ceil() > i32::MAX as f64
                        || size.w.round() < 1.0 || size.h.round() < 1.0
                        || position.x as f64 + size.w.ceil() > i32::MAX as f64
                        || position.y as f64 + size.h.ceil() > i32::MAX as f64
                    {
                        resource.failed();
                        return;
                    }
                    updates.push((output.clone(), position, transform, Scale::Fractional(scale)));
                }
                if matches!(request, config::Request::Apply) {
                    for (output, position, transform, scale) in updates {
                        output.change_current_state(None, Some(transform), Some(scale), Some(position));
                        state.space.map_output(&output, position);
                        layer_map_for_output(&output).arrange();
                        state.backend_data.reset_buffers(&output);
                    }
                    state.output_management.refresh::<B>(&state.space, display);
                }
                resource.succeeded();
            }
            _ => {}
        }
    }
}

impl ConfigurationState {
    fn add(&mut self, resource: &ZwlrOutputConfigurationV1, head: ZwlrOutputHeadV1, changes: Option<Arc<Mutex<HeadChanges>>>) {
        if self.heads.iter().any(|(configured, _)| *configured == head) {
            resource.post_error(config::Error::AlreadyConfiguredHead, "head already configured");
        } else {
            self.heads.push((head, changes));
        }
    }
}

impl<B: Backend> Dispatch<ZwlrOutputConfigurationHeadV1, ConfigurationHead> for dreemurrState<B> {
    fn request(_: &mut Self, _: &Client, resource: &ZwlrOutputConfigurationHeadV1, request: config_head::Request, data: &ConfigurationHead, _: &DisplayHandle, _: &mut DataInit<'_, Self>) {
        let Some(configuration) = data.configuration.data::<Configuration>() else { return };
        if !data.configuration.is_alive() { return; }
        if configuration.inner.lock().unwrap().used {
            data.configuration.post_error(config::Error::AlreadyUsed, "configuration already submitted");
            return;
        }
        let mut changes = data.changes.lock().unwrap();
        let duplicate = match request {
            config_head::Request::SetMode { mode } => {
                if mode.data::<ZwlrOutputHeadV1>() != Some(&data.head) {
                    resource.post_error(config_head::Error::InvalidMode, "mode belongs to another head");
                    return;
                }
                let output = data.head.data::<Output>().unwrap();
                let Some(mode) = output.current_mode() else { return };
                changes.mode.replace(mode).is_some()
            }
            config_head::Request::SetCustomMode { width, height, refresh } => {
                if width <= 0 || height <= 0 || refresh < 0 {
                    resource.post_error(config_head::Error::InvalidCustomMode, "invalid custom mode");
                    return;
                }
                let refresh = if refresh == 0 {
                    data.head.data::<Output>().and_then(Output::current_mode).map_or(0, |mode| mode.refresh)
                } else { refresh };
                changes.mode.replace(Mode { size: (width, height).into(), refresh }).is_some()
            }
            config_head::Request::SetPosition { x, y } => changes.position.replace((x, y).into()).is_some(),
            config_head::Request::SetTransform { transform: WEnum::Value(transform) } => {
                let transform = match transform {
                    wl_output::Transform::Normal => Transform::Normal,
                    wl_output::Transform::_90 => Transform::_90,
                    wl_output::Transform::_180 => Transform::_180,
                    wl_output::Transform::_270 => Transform::_270,
                    wl_output::Transform::Flipped => Transform::Flipped,
                    wl_output::Transform::Flipped90 => Transform::Flipped90,
                    wl_output::Transform::Flipped180 => Transform::Flipped180,
                    wl_output::Transform::Flipped270 => Transform::Flipped270,
                    _ => return,
                };
                changes.transform.replace(transform).is_some()
            }
            config_head::Request::SetTransform { .. } => {
                resource.post_error(config_head::Error::InvalidTransform, "unknown output transform");
                return;
            }
            config_head::Request::SetScale { scale } => {
                if scale <= 0.0 {
                    resource.post_error(config_head::Error::InvalidScale, "scale must be positive");
                    return;
                }
                changes.scale.replace(scale).is_some()
            }
            _ => return,
        };
        if duplicate { resource.post_error(config_head::Error::AlreadySet, "property already set"); }
    }
}

impl<B: Backend> Dispatch<ZwlrOutputHeadV1, Output> for dreemurrState<B> {
    fn request(_: &mut Self, _: &Client, _: &ZwlrOutputHeadV1, _: head::Request, _: &Output, _: &DisplayHandle, _: &mut DataInit<'_, Self>) {}
}

impl<B: Backend> Dispatch<ZwlrOutputModeV1, ZwlrOutputHeadV1> for dreemurrState<B> {
    fn request(_: &mut Self, _: &Client, _: &ZwlrOutputModeV1, _: <ZwlrOutputModeV1 as Resource>::Request, _: &ZwlrOutputHeadV1, _: &DisplayHandle, _: &mut DataInit<'_, Self>) {}
}
