"""Useful traits for SVG elements.

Traits are mixins that are used to add common functionality to SVG elements.

For example, we want to be able to normalize the `pathLength` attribute of
all shapes in SVG. Therefore, the `Shape` trait contains the `set_path_length`
method. Elements that are shapes inherit from the `Shape` trait and therefore
automatically have the `set_path_length` method.

This approach allows us to define common functionality in one place and reuse
it on different elements.

Most traits are defined based on the "1.6 Definitions" section of the SVG 1.1
specification.
"""

from __future__ import annotations

import abc

from typing_extensions import TYPE_CHECKING

from svglab.attrparse.length import Length
from svglab.attrparse.path_data import PathData
from svglab.attrs.attrdefs import PathLengthAttr
from svglab.attrs.attrgroups import (
    AnimationEventsAttrs,
    AnimationTimingAttrs,
    FilterPrimitivesAttrs,
    GraphicalEventsAttrs,
)
from svglab.attrs.typedefs import (
    Dasharray,
    Inherit,
    None_,
    Number,
    Percentage,
)
from svglab.entities import Element as BaseElement
from svglab.graphics import (
    BBox,
    Mask,
    bbox,
    mask,
    visible_bbox,
    visible_mask,
)
from svglab.models import Attr
from svglab.reify import (
    Animation,
    Descriptive,
    FontSizeScaled,
    Markable,
    PercentageDefaults,
    RenderedIndirectly,
    SimilarityGeometry,
    StrokeWidthScaled,
    TransformInheritedByChildren,
    UniformlyScalableGeometry,
)


if TYPE_CHECKING:
    from svglab.elements.elements import Path


# common attributes are defined directly on the Element class
class Element(BaseElement):
    """An SVG element."""


class _GraphicalOperations(Element):
    def get_bbox(self, *, visible_only: bool = False) -> BBox | None:
        """Compute the bounding box of this element.

        The bounding box is the smallest rectangle that contains the entire
        element. If the element is not visible, the bounding box is `None`.

        Args:
            visible_only: If `True`, only the visible parts of the element are
                considered when computing the bounding box. If `False`, the
                bounding box includes all parts of the element (even if they
                are transparent).

        Returns:
            The bounding box of the element, or `None` if the element is not
            visible. The bounding box is a tuple of the form `(x_min, y_min,
            x_max, y_max)`, in pixels of the image that the root `svg`
            element renders to. `x_max` and `y_max` are exclusive: they lie
            one past the last covered pixel, so the box is `x_max - x_min`
            pixels wide and `y_max - y_min` pixels tall.

        Raises:
            ValueError: If the element is not part of an SVG tree, or if the
                size of the image cannot be determined.

        """
        return visible_bbox(self) if visible_only else bbox(self)

    def get_mask(
        self,
        *,
        visible_only: bool = False,
        width: float | None = None,
        height: float | None = None,
    ) -> Mask:
        """Create a mask of this element.

        A mask is a 2D boolean array with `True` values where the element is
        located (or visible) in the rendered SVG and `False` values elsewhere.

        If only one of `width` and `height` is given, the other is calculated
        to preserve the aspect ratio of the root SVG element. If both are
        given, the SVG is scaled to fit inside them, preserving its aspect
        ratio.

        Args:
            visible_only: If `True`, only the visible parts of the element are
                included in the mask. If `False`, the mask includes all parts
                of the element (even if they are transparent).
            width: The width of the mask. If `None`, the width of the root
                SVG element in the tree is used.
            height: The height of the mask. If `None`, the height of the root
                SVG element in the tree is used.

        Returns:
            A 2D boolean array representing the mask of the element.

        Raises:
            ValueError: If the element is not part of an SVG tree, or if the
                size of the mask cannot be determined or is not positive.

        """
        return (
            visible_mask(self, width=width, height=height)
            if visible_only
            else mask(self, width=width, height=height)
        )


class GraphicsElement(_GraphicalOperations, GraphicalEventsAttrs, Element):
    """A graphics element.

    From the SVG 1.1 specification:
    > "One of the element types that can cause graphics to be drawn onto the
    target canvas."
    """


class Shape(PathLengthAttr, Markable, StrokeWidthScaled, GraphicsElement):
    """A shape.

    From the SVG 1.1 specification:
    > "A graphics element that is defined by some combination of straight lines
    and curves."
    """

    def set_path_length(self, value: float) -> None:
        """Set a new value for the `pathLength` attribute.

        This method sets a new value for the `pathLength` attribute and scales
        the shape's `stroke-dasharray` and `stroke-dashoffset` attributes
        so that the visual appearance of the shape remains unchanged.

        The shape must have the `pathLength` attribute defined. Percentage
        values are not scaled.

        Args:
            value: The new value for the `pathLength` attribute. Must be
                positive.

        Raises:
            ValueError: If the `value` is not positive.
            RuntimeError: If the current path length is `None`.

        """
        if value <= 0:
            raise ValueError("Path length must be positive")

        if self.pathLength is None:
            raise RuntimeError("Current pathLength must not be None")

        ratio = value / self.pathLength

        # distances along the path are measured against `pathLength`, so
        # they scale with it; a percentage is of the length already
        if isinstance(self.stroke_dasharray, list):
            self.stroke_dasharray: Attr[None_ | Dasharray | Inherit] = [
                dash if dash.unit == "%" else dash * ratio
                for dash in self.stroke_dasharray
            ]
        if (
            isinstance(self.stroke_dashoffset, Length)
            and self.stroke_dashoffset.unit != "%"
        ):
            self.stroke_dashoffset: Attr[Percentage | Length | Inherit] = (
                self.stroke_dashoffset * ratio
            )

        self.pathLength: Attr[Number] = value


class BasicShape(Shape, metaclass=abc.ABCMeta):
    """A basic shape.

    From the SVG 1.1 specification:
    > "Standard shapes which are predefined in SVG as a convenience for common
    graphical operations."
    """

    @abc.abstractmethod
    def to_path_data(self) -> PathData:
        """Convert this basic shape into path data.

        The resulting path data produce the same visual result as the original
        basic shape.

        Returns:
            A `PathData` instance representing the path data.

        Raises:
            SvgUnitConversionError: If a length attribute is not convertible
                to user units.

        """
        ...

    @abc.abstractmethod
    def to_path(self) -> Path:
        """Convert this basic shape into a `Path` element.

        The resulting `Path` element's path data produce the same visual result
        as the original basic shape. The `Path` element will have the same
        attributes as the original basic shape, except for those that define
        its geometry (such as `x`, `width` or `r`), which `d` replaces.

        The resulting element is detached from the element tree; its parent is
        `None`, and it holds deep copies of the children of this shape.

        Returns:
            A `Path` element representing the basic shape.

        Raises:
            SvgUnitConversionError: If a length attribute is not convertible
                to user units.

        """
        ...


class AnimationElement(
    AnimationEventsAttrs,
    AnimationTimingAttrs,
    Animation,
    RenderedIndirectly,
    Element,
):
    """An animation element.

    From the SVG 1.1 specification:
    > "An animation element is an element that can be used to animate the
    attribute or property value of another element."
    """


class ContainerElement(
    _GraphicalOperations, GraphicalEventsAttrs, Element
):
    """A container element.

    From the SVG 1.1 specification:
    > "An element which can have graphics elements and other container elements
    as child elements."
    """


class DescriptiveElement(Descriptive, RenderedIndirectly, Element):
    """A descriptive element.

    From the SVG 1.1 specification:
    > "An element which provides supplementary descriptive information about
    its parent."
    """


class FilterPrimitiveElement(
    FilterPrimitivesAttrs, RenderedIndirectly, Element
):
    """A filter primitive element.

    From the SVG 1.1 specification:
    > "A filter primitive element is one that can be used as a child of
    a `filter` element to specify a node in the filter graph."
    """


class GradientElement(
    SimilarityGeometry, PercentageDefaults, RenderedIndirectly, Element
):
    """A gradient element.

    From the SVG 1.1 specification:
    > "A gradient element is one that defines a gradient paint server."
    """


class GraphicsReferencingElement(Element):
    """A graphics referencing element.

    From the SVG 1.1 specification:
    > "A graphics element which uses a reference to a different document or
    element as the source of its graphical content."
    """


class LightSourceElement(RenderedIndirectly, Element):
    """A light source element.

    From the SVG 1.1 specification:
    > "A light source element is one that can specify light source information
    for an `feDiffuseLighting` or `feSpecularLighting` element."
    """


class StructuralElement(Element):
    """A structural element.

    From the SVG 1.1 specification:
    > "The structural elements are those which define the primary structure of
    an SVG document."
    """


class TextContentElement(
    UniformlyScalableGeometry,
    TransformInheritedByChildren,
    FontSizeScaled,
    StrokeWidthScaled,
    GraphicsElement,
):
    """A text content element.

    From the SVG 1.1 specification:
    > "A text content element is an SVG element that causes a text string to be
    rendered onto the canvas."
    """


class TextContentChildElement(Element):
    """A text content child element.

    From the SVG 1.1 specification:
    > "A text content child element is a text content element that is allowed
    as a descendant of another text content element."
    """


class TextContentBlockElement(Element):
    """A text content block element.

    From the SVG 1.1 specification:
    > "A text content block element is a text content element that serves as a
    standalone element for a unit of text, and which may optionally contain
    certain child text content elements (e.g. `tspan`)."
    """
