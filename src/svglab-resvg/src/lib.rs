mod errors;
mod fonts;
mod raster;

use std::path::PathBuf;
use std::str::FromStr;

use pyo3::prelude::*;
use pyo3::types::PyBytes;
use resvg::usvg;

use crate::errors::Error;
use crate::fonts::{FontOptions, build_fonts, default_family};
use crate::raster::rasterize;

fn parse<T: FromStr>(name: &str, value: &str) -> Result<T, Error> {
    value
        .parse()
        .map_err(|_| Error::Value(format!("invalid {name}: {value:?}")))
}

/// Render an SVG document into unpremultiplied RGBA pixels.
#[pyfunction]
#[pyo3(signature = (
    svg,
    *,
    background,
    cursive_family,
    default_size,
    dpi,
    fantasy_family,
    font_dirs,
    font_family,
    font_files,
    font_size,
    image_rendering,
    languages,
    monospace_family,
    resources_dir,
    sans_serif_family,
    serif_family,
    shape_rendering,
    skip_system_fonts,
    style_sheet,
    text_rendering,
    zoom,
))]
fn render(
    py: Python<'_>,
    svg: String,
    background: Option<(u8, u8, u8, u8)>,
    cursive_family: Option<String>,
    default_size: (f32, f32),
    dpi: f32,
    fantasy_family: Option<String>,
    font_dirs: Vec<PathBuf>,
    font_family: Option<String>,
    font_files: Vec<PathBuf>,
    font_size: f32,
    image_rendering: &str,
    languages: Vec<String>,
    monospace_family: Option<String>,
    resources_dir: Option<PathBuf>,
    sans_serif_family: Option<String>,
    serif_family: Option<String>,
    shape_rendering: &str,
    skip_system_fonts: bool,
    style_sheet: Option<String>,
    text_rendering: &str,
    zoom: f32,
) -> PyResult<(u32, u32, Py<PyBytes>)> {
    let (width, height) = default_size;

    let default_size = usvg::Size::from_wh(width, height)
        .ok_or_else(|| Error::Value(format!("invalid default_size: {width}x{height}")))?;

    let image_rendering: usvg::ImageRendering = parse("image_rendering", image_rendering)?;
    let shape_rendering: usvg::ShapeRendering = parse("shape_rendering", shape_rendering)?;
    let text_rendering: usvg::TextRendering = parse("text_rendering", text_rendering)?;

    let font_options = FontOptions {
        cursive_family,
        fantasy_family,
        font_dirs,
        font_files,
        monospace_family,
        sans_serif_family,
        serif_family,
        skip_system_fonts,
    };

    let (width, height, pixels) = py.detach(move || {
        let fonts = build_fonts(&font_options)?;
        let font_family = font_family.unwrap_or_else(|| default_family(&fonts));

        let options = usvg::Options {
            default_size,
            dpi,
            font_family,
            font_size,
            image_rendering,
            languages,
            resources_dir,
            shape_rendering,
            style_sheet,
            text_rendering,
            ..usvg::Options::default()
        };

        let font_resolver = usvg::FontdbResolver::new(move || fonts);
        let resolvers = usvg::Resolvers {
            font: &font_resolver,
            ..usvg::Resolvers::default()
        };

        rasterize(&svg, &options, &resolvers, background, zoom)
    })?;

    Ok((width, height, PyBytes::new(py, &pixels).unbind()))
}

#[pymodule]
mod _resvg {
    use pyo3::prelude::*;

    #[pymodule_export]
    use super::render;
    #[pymodule_export]
    use crate::errors::RenderError;

    #[pymodule_init]
    fn init(module: &Bound<'_, PyModule>) -> PyResult<()> {
        let _ = pyo3_log::try_init();

        module.add(
            "PanicError",
            module.py().get_type::<pyo3::panic::PanicException>(),
        )
    }
}
