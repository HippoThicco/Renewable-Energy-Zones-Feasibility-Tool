"""Apply public-layer display styles and matching ArcGIS polygon renderers."""


def polygon_symbol(color, fill_opacity=0.38, stroke_color=None):
    rgb = [int(color[index:index + 2], 16) for index in (1, 3, 5)]
    stroke_color = stroke_color or color
    stroke_rgb = [int(stroke_color[index:index + 2], 16) for index in (1, 3, 5)]
    return {
        "type": "esriSFS",
        "style": "esriSFSSolid",
        "color": [*rgb, round(255 * fill_opacity)],
        "outline": {
            "type": "esriSLS", "style": "esriSLSSolid",
            "color": [*stroke_rgb, 217], "width": 0.7,
        },
    }


def configure_public_categories(entry, styles):
    style = styles.get(entry["id"])
    if style is None:
        return
    for field in ("classField", "legendTitle", "legendNote", "legend"):
        if field in style:
            entry[field] = style[field]
    if style.get("classField"):
        renderer = {
            "type": "uniqueValue",
            "field1": entry["classField"],
            "defaultSymbol": polygon_symbol(style.get("fallbackColor", "#7f8c8d")),
            "defaultLabel": "Unspecified",
            "uniqueValueInfos": [
                {"value": part["value"], "label": part["label"], "symbol": polygon_symbol(part["color"])}
                for part in entry["legend"] if not part.get("default")
            ],
        }
    else:
        part = entry["legend"][0]
        renderer = {
            "type": "simple", "label": part["label"],
            "symbol": polygon_symbol(part["color"], part["fillOpacity"], part["strokeColor"]),
        }
    entry["dynamicLayers"] = [
        {"id": layer_id, "source": {"type": "mapLayer", "mapLayerId": layer_id},
         "drawingInfo": {"renderer": renderer}}
        for layer_id in entry["sublayers"]
    ]
