"""Millimetre geometry from the released Gerber primitives and KiCad plot origin."""
from itertools import groupby

from gerbonara import graphic_primitives as gp
from gerbonara.graphic_objects import Region
from gerbonara.utils import MM, approximate_arc
from shapely import union_all
from shapely.geometry import LineString, Point, Polygon


def require(condition, message):
    if not condition:
        raise ValueError(message)


def film_shape(primitive):
    if isinstance(primitive, gp.Circle):
        return Point(primitive.x, primitive.y).buffer(primitive.r, quad_segs=32)
    if isinstance(primitive, gp.Line):
        line = LineString([(primitive.x1, primitive.y1), (primitive.x2, primitive.y2)])
        return line.buffer(primitive.width / 2, quad_segs=32)
    if isinstance(primitive, gp.Arc):
        # A filled legend dot can be plotted as two arcs with a zero inner radius.
        pts = approximate_arc(primitive.cx, primitive.cy, primitive.x1, primitive.y1,
                              primitive.x2, primitive.y2, primitive.clockwise, max_error=.001)
        return LineString(pts).buffer(primitive.width / 2, quad_segs=32)
    # KiCad's zone contours connect their holes to the outer polygon by a cut
    # traced twice. The zero-width buffer removes this cut and preserves the holes.
    points = primitive.to_arc_poly().approximate_arcs(max_error=.001).outline
    return Polygon(points).buffer(0)


def positive_image(film):
    shapes = []
    regions = []
    for obj in film.objects:
        for part in obj.to_primitives(MM):
            require(part.polarity_dark, "Unexpected clear primitive in copper or stencil")
            shape = film_shape(part)
            shapes.append(shape)
            if isinstance(obj, Region):
                regions.append(shape)
    return union_all(shapes), regions


def cam_xy(board, point):
    origin = board.GetDesignSettings().GetAuxOrigin()
    return (point.x - origin.x) / 1e6, (origin.y - point.y) / 1e6


def composited_image(film):
    """Apply dark and clear exposures in file order, including mask subtraction."""
    image = Polygon()
    primitives = (p for obj in film.objects for p in obj.to_primitives(MM))
    for dark, group in groupby(primitives, key=lambda p: p.polarity_dark):
        shapes = union_all([film_shape(p) for p in group])
        image = image.union(shapes) if dark else image.difference(shapes)
    return image
