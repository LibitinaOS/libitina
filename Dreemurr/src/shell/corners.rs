use std::{collections::HashMap, rc::Rc};

use smithay::{
    backend::renderer::{
        Renderer,
        element::{Element, Id, Kind, RenderElement, UnderlyingStorage},
        utils::{CommitCounter, DamageSet, OpaqueRegions},
    },
    utils::{Buffer, Logical, Physical, Rectangle, Scale, Size, Transform, user_data::UserDataMap},
};

pub(super) const RADIUS: f64 = 10.0;

pub(super) struct RoundedRect {
    bands: Vec<Rectangle<i32, Physical>>,
    inner: [Rectangle<i32, Physical>; 2],
}

impl RoundedRect {
    pub(super) fn new(bounds: Rectangle<i32, Physical>, scale: Scale<f64>) -> Self {
        let rx = (RADIUS * scale.x).round().min(f64::from(bounds.size.w / 2));
        let ry = (RADIUS * scale.y).round().min(f64::from(bounds.size.h / 2));
        let edge = ry as i32;
        let mut bands: Vec<Rectangle<i32, Physical>> = Vec::with_capacity(2 * edge as usize + 1);
        // Rasterize at pixel centers. Consecutive rows with equal insets share a band.
        let mut push_band = |y: i32, height: i32, inset: i32| {
            if height <= 0 || bounds.size.w <= 2 * inset {
                return;
            }
            let band = Rectangle::new(
                (bounds.loc.x + inset, bounds.loc.y + y).into(),
                (bounds.size.w - 2 * inset, height).into(),
            );
            if let Some(last) = bands.last_mut()
                && last.loc.x == band.loc.x && last.size.w == band.size.w
                && last.loc.y + last.size.h == band.loc.y
            {
                last.size.h += height;
            } else {
                bands.push(band);
            }
        };
        let inset = |row: i32| {
            let dy = (ry - f64::from(row) - 0.5) / ry;
            (rx * (1.0 - (1.0 - dy * dy).sqrt()) - 0.5).ceil() as i32
        };
        for y in 0..edge {
            push_band(y, 1, inset(y));
        }
        push_band(edge, bounds.size.h - 2 * edge, 0);
        for y in (0..edge).rev() {
            push_band(bounds.size.h - y - 1, 1, inset(y));
        }
        let horizontal = Rectangle::new(
            (bounds.loc.x, bounds.loc.y + edge).into(),
            (bounds.size.w, bounds.size.h - 2 * edge).into(),
        );
        let vertical = Rectangle::new(
            (bounds.loc.x + rx as i32, bounds.loc.y).into(),
            (bounds.size.w - 2 * rx as i32, bounds.size.h).into(),
        );
        Self { bands, inner: [horizontal, vertical] }
    }

    fn clip(&self, geometry: Rectangle<i32, Physical>) -> Option<Vec<Rectangle<i32, Physical>>> {
        if self.inner.iter().any(|safe| safe.contains_rect(geometry)) {
            return None;
        }
        Some(self.bands.iter().filter_map(|band| {
            let mut rect = band.intersection(geometry)?;
            rect.loc -= geometry.loc;
            Some(rect)
        }).collect())
    }

    pub(super) fn contains(bounds: Rectangle<i32, Logical>, point: smithay::utils::Point<f64, Logical>) -> bool {
        if !bounds.to_f64().contains(point) {
            return false;
        }
        let local = point - bounds.loc.to_f64();
        let rx = RADIUS.min(f64::from(bounds.size.w / 2));
        let ry = RADIUS.min(f64::from(bounds.size.h / 2));
        if rx == 0.0 || ry == 0.0 {
            return true;
        }
        let x = (rx - local.x.min(f64::from(bounds.size.w) - local.x)).max(0.0) / rx;
        let y = (ry - local.y.min(f64::from(bounds.size.h) - local.y)).max(0.0) / ry;
        x * x + y * y <= 1.0
    }
}

#[derive(Default)]
pub(super) struct CornerHistory {
    // A window can be displayed on outputs with different fractional scales.
    scales: HashMap<(u64, u64), HashMap<Id, ClipHistory>>,
}

impl CornerHistory {
    pub(super) fn for_scale(&mut self, scale: Scale<f64>) -> CornerFrame<'_> {
        let key = (scale.x.to_bits(), scale.y.to_bits());
        if self.scales.len() >= 8 && !self.scales.contains_key(&key) {
            self.scales.clear();
        }
        CornerFrame { clips: self.scales.entry(key).or_default() }
    }
}

#[derive(Default)]
struct ClipHistory {
    mask: Option<Rc<[Rectangle<i32, Physical>]>>,
    source: CommitCounter,
    counter: CommitCounter,
    mask_commit: CommitCounter,
    used: bool,
}

pub(super) struct CornerFrame<'a> {
    clips: &'a mut HashMap<Id, ClipHistory>,
}

impl CornerFrame<'_> {
    pub(super) fn wrap<E: Element>(
        &mut self, element: E, rounded: Option<&RoundedRect>, scale: Scale<f64>,
    ) -> RoundedElement<E> {
        let geometry = element.geometry(scale);
        let mask = rounded.and_then(|rounded| rounded.clip(geometry));
        let source = element.current_commit();
        let history = self.clips.entry(element.id().clone()).or_default();
        history.used = true;
        if history.mask.as_deref() != mask.as_deref() {
            history.counter.increment();
            history.mask_commit = history.counter;
            history.mask = mask.map(Rc::from);
        } else if history.source != source {
            // Preserve buffer damage for consecutive commits. Larger gaps may have lost
            // history, so treat those as a mask change and damage the full element.
            history.counter.increment();
            if source.distance(Some(history.source)) != Some(1) {
                history.mask_commit = history.counter;
            }
        }
        history.source = source;
        RoundedElement {
            element,
            mask: history.mask.clone(),
            size: geometry.size,
            counter: history.counter,
            mask_commit: history.mask_commit,
        }
    }
}

impl Drop for CornerFrame<'_> {
    fn drop(&mut self) {
        self.clips.retain(|_, history| std::mem::take(&mut history.used));
    }
}

pub struct RoundedElement<E> {
    element: E,
    mask: Option<Rc<[Rectangle<i32, Physical>]>>,
    size: Size<i32, Physical>,
    counter: CommitCounter,
    mask_commit: CommitCounter,
}

impl<E: Element> Element for RoundedElement<E> {
    fn id(&self) -> &Id { self.element.id() }
    fn src(&self) -> Rectangle<f64, Buffer> { self.element.src() }
    fn transform(&self) -> Transform { self.element.transform() }
    fn geometry(&self, scale: Scale<f64>) -> Rectangle<i32, Physical> { self.element.geometry(scale) }
    fn alpha(&self) -> f32 { self.element.alpha() }
    fn kind(&self) -> Kind { self.element.kind() }
    fn current_commit(&self) -> CommitCounter { self.counter }

    fn damage_since(&self, scale: Scale<f64>, previous: Option<CommitCounter>) -> DamageSet<i32, Physical> {
        if previous.is_none_or(|previous| previous < self.mask_commit) {
            // Include newly uncovered pixels so the desktop behind the corner is repainted.
            return DamageSet::from_slice(&[Rectangle::from_size(self.geometry(scale).size)]);
        }
        let source = self.element.current_commit();
        let previous = self.counter.distance(previous)
            .and_then(|distance| source.distance(Some(CommitCounter::default()))?.checked_sub(distance))
            .map(CommitCounter::from);
        self.element.damage_since(scale, previous)
    }

    fn opaque_regions(&self, scale: Scale<f64>) -> OpaqueRegions<i32, Physical> {
        let opaque = self.element.opaque_regions(scale);
        let Some(mask) = &self.mask else { return opaque };
        opaque.iter().flat_map(|rect| mask.iter().filter_map(|band| rect.intersection(*band))).collect()
    }
}

impl<R: Renderer, E: RenderElement<R>> RenderElement<R> for RoundedElement<E> {
    fn draw(
        &self, frame: &mut R::Frame<'_, '_>, src: Rectangle<f64, Buffer>, dst: Rectangle<i32, Physical>,
        damage: &[Rectangle<i32, Physical>], opaque: &[Rectangle<i32, Physical>], cache: Option<&UserDataMap>,
    ) -> Result<(), R::Error> {
        let Some(mask) = &self.mask else {
            return self.element.draw(frame, src, dst, damage, opaque, cache);
        };
        if self.size.is_empty() {
            return Ok(());
        }
        let scale = dst.size.to_f64() / self.size.to_f64();
        let damage: DamageSet<_, _> = mask.iter().flat_map(|band| {
            let band = Rectangle::from_extremities(
                band.loc.to_f64().upscale(scale).to_i32_round(),
                (band.loc + band.size.to_point()).to_f64().upscale(scale).to_i32_round(),
            );
            damage.iter().filter_map(move |rect| band.intersection(*rect))
        }).collect();
        if damage.is_empty() {
            return Ok(());
        }
        self.element.draw(frame, src, dst, &damage, opaque, cache)
    }

    fn underlying_storage(&self, renderer: &mut R) -> Option<UnderlyingStorage<'_>> {
        // KMS plane scanout bypasses draw(), so a clipped element must be composed.
        if self.mask.is_some() { None } else { self.element.underlying_storage(renderer) }
    }
}
