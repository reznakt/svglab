use resvg::{tiny_skia, usvg};

use crate::errors::Error;

const STACK_BASE: usize = 1 << 20; // 1 MiB
const STACK_PER_LEVEL: usize = 5 << 10; // 5 KiB

fn estimate_stack_size(max_depth: u32) -> usize {
    usize::try_from(max_depth)
        .unwrap_or(usize::MAX)
        .saturating_mul(STACK_PER_LEVEL)
        .saturating_add(STACK_BASE)
}

fn allocate_pixmap(size: tiny_skia::IntSize) -> Result<tiny_skia::Pixmap, Error> {
    let too_large = || {
        Error::Memory(format!(
            "cannot allocate a {}x{} image",
            size.width(),
            size.height()
        ))
    };

    let len = usize::try_from(size.width())
        .ok()
        .and_then(|width| width.checked_mul(usize::try_from(size.height()).ok()?))
        .and_then(|pixels| pixels.checked_mul(tiny_skia::BYTES_PER_PIXEL))
        .ok_or_else(too_large)?;

    let mut probe = Vec::<u8>::new();
    probe.try_reserve_exact(len).map_err(|_| too_large())?;
    drop(probe);

    tiny_skia::Pixmap::from_vec(vec![0; len], size).ok_or_else(too_large)
}

pub(crate) fn rasterize(
    svg: &str,
    options: &usvg::Options,
    resolvers: &usvg::Resolvers<'_>,
    background: Option<(u8, u8, u8, u8)>,
    zoom: f32,
) -> Result<(u32, u32, Vec<u8>), Error> {
    let stack_size = estimate_stack_size(options.max_depth);

    stacker::maybe_grow(stack_size, stack_size, || {
        render_pixels(svg, options, resolvers, background, zoom)
    })
}

fn render_pixels(
    svg: &str,
    options: &usvg::Options,
    resolvers: &usvg::Resolvers<'_>,
    background: Option<(u8, u8, u8, u8)>,
    zoom: f32,
) -> Result<(u32, u32, Vec<u8>), Error> {
    if !zoom.is_finite() || zoom <= 0.0 {
        return Err(Error::Value(format!(
            "zoom must be positive and finite: {zoom}"
        )));
    }

    let tree = usvg::Tree::from_str(svg, options, resolvers)
        .map_err(|error| Error::Render(format!("cannot parse SVG: {error}")))?;

    let size = tree
        .size()
        .scale_by(zoom)
        .ok_or_else(|| Error::Render(format!("invalid image size: {:?}", tree.size())))?
        .to_int_size();

    let mut pixmap = allocate_pixmap(size)?;

    if let Some((red, green, blue, alpha)) = background {
        pixmap.fill(tiny_skia::Color::from_rgba8(red, green, blue, alpha));
    }

    resvg::render(
        &tree,
        tiny_skia::Transform::from_scale(zoom, zoom),
        &mut pixmap.as_mut(),
    );

    Ok((pixmap.width(), pixmap.height(), pixmap.take_demultiplied()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fonts::{FontOptions, font_resolver};

    const CONSTRUCTS: [(&str, &str); 5] = [
        ("<g>", "</g>"),
        (r#"<svg width="4" height="4">"#, "</svg>"),
        ("<a>", "</a>"),
        ("<switch>", "</switch>"),
        (r#"<g mask="url(#m)">"#, "</g>"),
    ];

    fn nested(open: &str, close: &str, depth: usize) -> String {
        format!(
            concat!(
                r#"<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4">"#,
                r#"<mask id="m"><rect width="4" height="4" fill="white"/></mask>"#,
                r#"<filter id="f"><feGaussianBlur stdDeviation="1"/></filter>"#,
                "{}",
                r#"<text y="4" font-size="4">x</text>"#,
                r#"<rect width="4" height="4" filter="url(#f)"/>"#,
                "{}</svg>",
            ),
            open.repeat(depth),
            close.repeat(depth),
        )
    }

    #[test]
    fn stack_budget_has_headroom() {
        let fonts = font_resolver(&FontOptions::default()).unwrap();
        let resolvers = usvg::Resolvers {
            font: &fonts,
            ..usvg::Resolvers::default()
        };

        for depth in [1_024, 10_000] {
            for (open, close) in CONSTRUCTS {
                let svg = nested(open, close, depth);
                let options = usvg::Options {
                    max_depth: u32::try_from(depth + 4).unwrap(),
                    ..usvg::Options::default()
                };

                stacker::grow(estimate_stack_size(options.max_depth) / 3 * 2, || {
                    render_pixels(&svg, &options, &resolvers, None, 1.0)
                })
                .unwrap();
            }
        }
    }

    #[test]
    #[ignore = "diagnostic"]
    fn stack_probe() {
        let var = |name: &str| std::env::var(name).unwrap().parse::<usize>().unwrap();
        let (open, close) = CONSTRUCTS[var("CONSTRUCT")];
        let depth = var("DEPTH");
        let svg = nested(open, close, depth);
        let fonts = font_resolver(&FontOptions::default()).unwrap();
        let resolvers = usvg::Resolvers {
            font: &fonts,
            ..usvg::Resolvers::default()
        };
        let options = usvg::Options {
            max_depth: u32::try_from(depth + 4).unwrap(),
            ..usvg::Options::default()
        };

        stacker::grow(
            estimate_stack_size(options.max_depth) * var("PERCENT") / 100,
            || render_pixels(&svg, &options, &resolvers, None, 1.0),
        )
        .unwrap();
    }
}
