use smithay::{output::Output, utils::{Buffer, Size, Transform}};

#[cfg(any(feature = "winit", feature = "x11", feature = "udev"))]
use smithay::{
    backend::renderer::{
        ExportMem, ImportAll, ImportMem, Offscreen, TextureMapping, damage::OutputDamageTracker,
        gles::GlesTexture,
    },
    desktop::Space,
    reexports::wayland_server::protocol::wl_shm,
    utils::Rectangle,
    wayland::{image_copy_capture::Frame, shm::with_buffer_contents_mut},
};
#[cfg(any(feature = "winit", feature = "x11", feature = "udev"))]
use std::error::Error;

#[cfg(any(feature = "winit", feature = "x11", feature = "udev"))]
use crate::{render::render_output, shell::WindowElement};

pub(crate) fn size(output: &Output) -> Option<Size<i32, Buffer>> {
    Some(output.current_transform().transform_size(output.current_mode()?.size)
        .to_logical(1).to_buffer(1, Transform::Normal))
}

#[cfg(any(feature = "winit", feature = "x11", feature = "udev"))]
pub(crate) fn copy_output<R>(
    renderer: &mut R, space: &Space<WindowElement>, output: &Output, frame: &Frame,
) -> Result<(), Box<dyn Error>>
where
    R: ImportAll + ImportMem + ExportMem + Offscreen<GlesTexture>,
    R::TextureId: Clone + Send + 'static,
    R::Error: 'static,
{
    use smithay::backend::allocator::Fourcc;

    let size = size(output).ok_or("output has no mode")?;
    let mut texture: GlesTexture = renderer.create_buffer(Fourcc::Argb8888, size)?;
    let mut target = renderer.bind(&mut texture)?;
    let scale = output.current_scale().fractional_scale();
    let mut damage = OutputDamageTracker::new(size.to_logical(1, Transform::Normal).to_physical(1), scale, Transform::Normal);
    let result = render_output(output, space, [], renderer, &mut target, &mut damage, 0, false)?;
    result.sync.wait()?;
    let mapping = renderer.copy_framebuffer(&target, Rectangle::from_size(size), Fourcc::Argb8888)?;
    let pixels = renderer.map_texture(&mapping)?;
    let flipped = mapping.flipped();

    let width = usize::try_from(size.w)?;
    let rows = usize::try_from(size.h)?;
    let row_bytes = width.checked_mul(4).ok_or("image dimensions overflow")?;
    let bytes = row_bytes.checked_mul(rows).ok_or("image dimensions overflow")?;
    if pixels.len() < bytes {
        return Err("renderer returned an incomplete image".into());
    }
    let buffer = frame.buffer();
    let copied = with_buffer_contents_mut(&buffer, |ptr, len, metadata| {
        if metadata.width != size.w || metadata.height != size.h
            || !matches!(metadata.format, wl_shm::Format::Argb8888 | wl_shm::Format::Xrgb8888)
        {
            return false;
        }
        let (Ok(offset), Ok(stride)) = (usize::try_from(metadata.offset), usize::try_from(metadata.stride)) else {
            return false;
        };
        if stride < row_bytes || stride.checked_mul(rows.saturating_sub(1))
            .and_then(|last| last.checked_add(offset))
            .and_then(|last| last.checked_add(row_bytes))
            .is_none_or(|end| end > len)
        {
            return false;
        }
        for row in 0..rows {
            let source = if flipped { rows - row - 1 } else { row } * row_bytes;
            // The SHM pool is client-owned. Write through raw pointers and never borrow it.
            unsafe {
                std::ptr::copy_nonoverlapping(
                    pixels.as_ptr().add(source),
                    ptr.add(offset + row * stride),
                    row_bytes,
                );
            }
        }
        true
    })?;
    if !copied {
        return Err("capture buffer did not match the output".into());
    }
    Ok(())
}
