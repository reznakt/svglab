import ast
import inspect

from svglab.attrs import attrdefs


def _is_attr(annotation: ast.expr) -> bool:
    return (
        isinstance(annotation, ast.Subscript)
        and isinstance(annotation.value, ast.Name)
        and annotation.value.id == "Attr"
    )


def test_attr_wraps_whole_annotations() -> None:
    tree = ast.parse(inspect.getsource(attrdefs))

    partial = [
        f"{cls.name}.{ast.unparse(field.target)}"
        for cls in tree.body
        if isinstance(cls, ast.ClassDef)
        for field in cls.body
        if isinstance(field, ast.AnnAssign)
        and not _is_attr(field.annotation)
    ]

    assert partial == []
