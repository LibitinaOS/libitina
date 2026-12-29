pub(crate) mod capture;
mod output;
mod toplevel;

pub(crate) use output::OutputManagement;
pub(crate) use toplevel::ForeignToplevel;

use crate::{dreemurrState, state::ClientState};
use smithay::reexports::wayland_server::Client;

pub(crate) fn trusted(client: &Client) -> bool {
    client.get_data::<ClientState>().is_some_and(|data| data.security_context.is_none())
}

impl<B: crate::state::Backend> dreemurrState<B> {
    fn refresh_capture_sessions(&mut self) {
        use smithay::{output::WeakOutput, utils::IsAlive};

        self.capture_sessions.retain(|session| {
            session.alive() && session.source().user_data().get::<WeakOutput>()
                .and_then(WeakOutput::upgrade)
                .is_some_and(|output| self.space.output_geometry(&output).is_some())
        });
        for session in std::mem::take(&mut self.capture_sessions) {
            if let Some(constraints) = smithay::wayland::image_copy_capture::ImageCopyCaptureHandler::capture_constraints(
                self, &session.source(),
            ) && session.current_constraints().is_none_or(|old| old.size != constraints.size)
            {
                session.update_constraints(constraints);
            }
            self.capture_sessions.push(session);
        }
    }

    pub(crate) fn refresh_protocols(&mut self) {
        self.output_management.refresh::<B>(&self.space, &self.display_handle);
        self.refresh_foreign_toplevels();
        self.refresh_capture_sessions();
    }
}
