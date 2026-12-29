use smithay::{
    backend::{
        allocator::Fourcc,
        renderer::{
            ImportMem, Renderer,
            element::{Kind, memory::{MemoryRenderBuffer, MemoryRenderBufferRenderElement}},
        },
    },
    utils::{Logical, Physical, Point, Rectangle, Scale, Size, Transform},
};

use super::corners::RADIUS;

const CORNER: i32 = RADIUS as i32;
const SPREAD: i32 = 12;
const OFFSET_Y: i32 = 2;
const OUTSET: i32 = SPREAD + OFFSET_Y;
const SAMPLE_SIZE: i32 = 2 * CORNER + 1;

pub(super) struct WindowShadow {
    tiles: Vec<ShadowTile>,
}

struct ShadowTile {
    column: usize,
    row: usize,
    size: Size<i32, Logical>,
    buffer: MemoryRenderBuffer,
}

impl Default for WindowShadow {
    fn default() -> Self {
        let cuts = [-OUTSET, CORNER, CORNER + 1, SAMPLE_SIZE + OUTSET];
        let mut tiles = Vec::with_capacity(8);
        // The center is transparent. The four corners keep their shape while
        // the four one-pixel edge strips stretch to fit the window.
        for (row, y) in cuts.windows(2).enumerate() {
            for (column, x) in cuts.windows(2).enumerate() {
                if (column, row) == (1, 1) {
                    continue;
                }
                let size: Size<i32, Logical> = (x[1] - x[0], y[1] - y[0]).into();
                let mut pixels = Vec::new();
                for py in y[0]..y[1] {
                    for px in x[0]..x[1] {
                        let alpha = shadow_alpha(f64::from(px) + 0.5, f64::from(py) + 0.5);
                        pixels.extend_from_slice(&(u32::from(alpha) << 24).to_ne_bytes());
                    }
                }
                let buffer = MemoryRenderBuffer::from_slice(
                    &pixels, Fourcc::Argb8888, size.to_buffer(1, Transform::Normal),
                    1, Transform::Normal, None,
                );
                tiles.push(ShadowTile {
                    column, row, size, buffer,
                });
            }
        }
        Self { tiles }
    }
}

impl WindowShadow {
    pub(super) fn fits(size: Size<i32, Logical>) -> bool {
        size.w >= 2 * CORNER && size.h >= 2 * CORNER
    }


    pub(super) fn render<'a, R>(
        &'a self,
        renderer: &'a mut R,
        origin: Point<i32, Physical>,
        bounds: Rectangle<i32, Logical>,
        scale: Scale<f64>,
        alpha: f32,
    ) -> impl Iterator<Item = MemoryRenderBufferRenderElement<R>> + 'a
    where
        R: Renderer + ImportMem + 'a,
        R::TextureId: Clone + Send + 'static,
    {
        let x = [-OUTSET, CORNER, bounds.size.w - CORNER, bounds.size.w + OUTSET];
        let y = [-OUTSET, CORNER, bounds.size.h - CORNER, bounds.size.h + OUTSET];

        self.tiles.iter().filter_map(move |tile| {
            let size: Size<i32, Logical> = (
                x[tile.column + 1] - x[tile.column],
                y[tile.row + 1] - y[tile.row],
            ).into();
            if size.is_empty() {
                return None;
            }
            let location = bounds.loc + Point::from((x[tile.column], y[tile.row]));
            let physical = origin.to_f64() + location.to_f64().to_physical(scale);
            MemoryRenderBufferRenderElement::from_buffer(
                renderer,
                physical,
                &tile.buffer,
                Some(alpha),
                Some(Rectangle::from_size(tile.size.to_f64())),
                Some(size),
                Kind::Unspecified,
            ).ok()
        })
    }
}

fn distance(x: f64, y: f64) -> f64 {
    let half = f64::from(SAMPLE_SIZE) / 2.0;
    let x = (x - half).abs() - (half - RADIUS);
    let y = (y - half).abs() - (half - RADIUS);
    x.max(0.0).hypot(y.max(0.0)) + x.max(y).min(0.0) - RADIUS
}

fn shadow_alpha(x: f64, y: f64) -> u8 {
    if distance(x, y) <= 0.0 {
        return 0;
    }
    let falloff = (1.0 - distance(x, y - f64::from(OFFSET_Y)) / f64::from(SPREAD)).clamp(0.0, 1.0);
    (48.0 * falloff * falloff).round() as u8
}
