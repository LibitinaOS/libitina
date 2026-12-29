# SPDX-License-Identifier: GPL-3.0-or-later

import base64
import hashlib
from pathlib import Path
from urllib.parse import urlsplit

from gi.repository import GLib, Gtk


READ_MANIFEST = r"""
const link = document.querySelector('link[rel~="manifest"]');
const response = await fetch(link ? link.href : new URL('/manifest.json', location.href), {
    credentials: link?.crossOrigin === 'use-credentials' ? 'include' : 'omit',
    signal: AbortSignal.timeout(10000),
});
if (!response.ok) throw new Error('Could not load the web app manifest');
const manifest = await response.json();
const name = [manifest.name, manifest.short_name, document.title, location.hostname]
    .find(value => typeof value === 'string' && value.trim()).trim();

function appURL(value, base, fallback) {
    if (typeof value === 'string' && value.trim()) {
        try {
            const url = new URL(value, base);
            if (url.origin === location.origin && !url.username && !url.password)
                return url.href;
        } catch {}
    }
    return fallback;
}

const url = appURL(manifest.start_url, response.url, location.href);
const id = new URL(appURL(manifest.id, new URL('/', url), url));
id.hash = '';

let icon = null;
const icons = Array.isArray(manifest.icons) ? manifest.icons : [];
const iconSize = entry => {
    const sizes = typeof entry.sizes === 'string' ? entry.sizes.split(/\\s+/) : [];
    return Math.max(0, ...sizes.map(size => size === 'any' ? 256 : parseInt(size, 10) || 0));
};
const candidates = icons.filter(entry => entry && typeof entry.src === 'string');
candidates.sort((a, b) => Math.abs(iconSize(a) - 256) - Math.abs(iconSize(b) - 256));
for (const entry of candidates.slice(0, 8)) {
    try {
        const src = new URL(entry.src, response.url);
        if (!['http:', 'https:', 'data:'].includes(src.protocol)) continue;
        const imageResponse = await fetch(src, {signal: AbortSignal.timeout(3000)});
        if (!imageResponse.ok) continue;
        const bitmap = await createImageBitmap(await imageResponse.blob());
        const canvas = document.createElement('canvas');
        const scale = Math.min(256 / bitmap.width, 256 / bitmap.height);
        canvas.width = canvas.height = 256;
        const width = bitmap.width * scale, height = bitmap.height * scale;
        canvas.getContext('2d').drawImage(bitmap, (256 - width) / 2, (256 - height) / 2, width, height);
        bitmap.close();
        icon = canvas.toDataURL('image/png').split(',')[1];
        break;
    } catch {}
}
return JSON.stringify({
    name, url, id: id.href, icon,
    description: typeof manifest.description === 'string' ? manifest.description : '',
    categories: Array.isArray(manifest.categories) ? manifest.categories : [],
});
"""



# The first item is the main freedesktop category. A second item refines it.
MANIFEST_CATEGORIES = {
    'books': ('Office', 'Viewer'),
    'business': ('Office',),
    'communication': ('Network',),
    'developer': ('Development',),
    'education': ('Education',),
    'entertainment': ('AudioVideo',),
    'finance': ('Office', 'Finance'),
    'food': ('Utility',),
    'games': ('Game',),
    'government': ('Network',),
    'health': ('Education', 'MedicalSoftware'),
    'kids': ('Education',),
    'lifestyle': ('Utility',),
    'magazines': ('Office', 'Viewer'),
    'medical': ('Education', 'MedicalSoftware'),
    'music': ('AudioVideo', 'Audio'),
    'navigation': ('Education', 'Geography'),
    'news': ('Network', 'News'),
    'personalization': ('Settings',),
    'photo': ('Graphics', 'Photography'),
    'politics': ('Network',),
    'productivity': ('Office',),
    'security': ('System', 'Security'),
    'shopping': ('Network',),
    'social': ('Network',),
    'sports': ('Utility',),
    'travel': ('Utility',),
    'utilities': ('Utility',),
    'video': ('AudioVideo', 'Video'),
    'weather': ('Education', 'Science'),
}


def desktop_categories(categories):
    mapped = {}
    for category in categories:
        if isinstance(category, str):
            mapped.update(dict.fromkeys(MANIFEST_CATEGORIES.get(category.strip().lower(), ())))
    return list(mapped) or ['Network']


def is_web_url(uri):
    try:
        parsed = urlsplit(uri or '')
        return (parsed.scheme in ('http', 'https') and bool(parsed.hostname)
                and parsed.username is None and parsed.password is None)
    except ValueError:
        return False


def desktop_argument(value):
    for character in ('\\', '"', '`', '$'):
        value = value.replace(character, '\\' + character)
    return '"' + value.replace('%', '%%') + '"'


def install_web_app(metadata, launcher):
    name = ' '.join(metadata['name'].split())
    url = metadata['url']
    if not name or not is_web_url(url) or not is_web_url(metadata['id']):
        raise ValueError('Invalid web app name or URL')

    digest = hashlib.sha256(metadata['id'].encode()).hexdigest()[:24]
    app_id = f'org.libitina.Forum.WebApp{digest}'
    data_dir = Path(GLib.get_user_data_dir())
    applications = data_dir / 'applications'
    icons = data_dir / 'icons' / 'hicolor' / '256x256' / 'apps'
    applications.mkdir(parents=True, exist_ok=True)
    icons.mkdir(parents=True, exist_ok=True)
    icon_path = icons / f'{app_id}.png'

    if metadata['icon']:
        GLib.file_set_contents(str(icon_path), base64.b64decode(metadata['icon'], validate=True))
    else:
        pixbuf = Gtk.IconTheme.get_default().load_icon(
            'web-browser', 256, Gtk.IconLookupFlags.FORCE_SIZE)
        pixbuf.savev(str(icon_path), 'png', [], [])

    arguments = (str(launcher), f'--application-name={name}', f'--application-url={url}',
                 f'--application-id={app_id}')
    entry = GLib.KeyFile()
    group = 'Desktop Entry'
    for key, value in {
        'Type': 'Application',
        'Name': name,
        'Exec': ' '.join(map(desktop_argument, arguments)),
        'Icon': str(icon_path),
        'StartupWMClass': app_id,
    }.items():
        entry.set_string(group, key, value)
    entry.set_boolean(group, 'X-LibitinaOS-ForumPWA', True)
    entry.set_string_list(group, 'Categories', desktop_categories(metadata.get('categories', [])))
    description = metadata.get('description', '').strip()
    if description:
        entry.set_string(group, 'Comment', description)
    entry.save_to_file(str(applications / f'{app_id}.desktop'))
    return name
