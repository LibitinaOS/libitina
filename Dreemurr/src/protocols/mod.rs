mod output;
mod toplevel;

pub(crate) use output::OutputManagement;
pub(crate) use toplevel::ForeignToplevel;

use crate::{dreemurrState, state::ClientState};
use smithay::reexports::wayland_server::Client;

fn trusted(client: &Client) -> bool {
    client.get_data::<ClientState>().is_some_and(|data| data.security_context.is_none())
}

impl<B: crate::state::Backend> dreemurrState<B> {
    pub(crate) fn refresh_protocols(&mut self) {
        self.output_management.refresh::<B>(&self.space, &self.display_handle);
        self.refresh_foreign_toplevels();
    }
}
