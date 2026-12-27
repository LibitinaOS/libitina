# OpenWidgets - a desktop widget and news panel.
# Copyright (C) 2026 Pixel Prowler
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.

def get_widget():
    return {
        "html": """
<div class=\"small\">
  You can even link <a href=\"#\" data-external-url=\"https://en.wikipedia.org/wiki/Vivienne_Medrano\">any website you want!</a>
</div>
""".strip(),
        "css": """
/* Scoped via #widget-link */
#widget-link a { color: var(--fg); text-decoration: underline; }
""".strip(),
        "js": """
(function(){
  const root = window.WidgetHost && window.WidgetHost.body ? window.WidgetHost.body('link') : null;
  if (!root) return;

  root.addEventListener('click', (e) => {
    const a = e.target && e.target.closest ? e.target.closest('a[data-external-url]') : null;
    if (!a) return;
    e.preventDefault();
    const url = a.getAttribute('data-external-url') || '';
    if (url && window.WidgetHost && window.WidgetHost.openExternal) window.WidgetHost.openExternal(url);
  });
})();
""".strip(),
    }
