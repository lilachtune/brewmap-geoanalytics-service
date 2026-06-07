import h3
import json
from math import cos, radians


def get_hexagons_for_bbox(center_lat=43.115, center_lng=131.885, radius_km=12, resolution=8):
    """Return list of H3 indices covering a circle around center point (h3 v4 API)."""
    center_h3 = h3.latlng_to_cell(center_lat, center_lng, resolution)
    hex_radius_km = h3.average_hexagon_edge_length(resolution, unit="km")
    k_rings = int(radius_km / hex_radius_km) + 2

    hexagons = h3.grid_disk(center_h3, k_rings)

    result = []
    for hex_id in hexagons:
        lat, lng = h3.cell_to_latlng(hex_id)
        dist_km = _haversine(center_lat, center_lng, lat, lng)
        if dist_km <= radius_km:
            result.append(hex_id)

    return result


def h3_to_geojson(h3_index):
    """Return GeoJSON Polygon dict for a given H3 index (h3 v4 API)."""
    # cell_to_boundary returns list of (lat, lng) tuples
    boundary = h3.cell_to_boundary(h3_index)
    # GeoJSON uses [lng, lat]
    coords = [[lng, lat] for lat, lng in boundary]
    coords.append(coords[0])  # close ring
    return {
        "type": "Polygon",
        "coordinates": [coords]
    }


def h3_to_centroid(h3_index):
    """Return (lat, lng) centroid of hexagon."""
    return h3.cell_to_latlng(h3_index)


def _haversine(lat1, lon1, lat2, lon2):
    from math import sin, asin, sqrt
    R = 6371
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat/2)**2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon/2)**2
    return 2 * R * asin(sqrt(a))
