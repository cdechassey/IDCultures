"""
Outil de debug pour comprendre les erreurs "Input shapes do not overlap raster".
Usage:
  DJANGO_SETTINGS_MODULE=config.settings python scripts/debug_overlap.py --parcelle-id 82 --tuile /abs/path/to/tile.tif
Options utiles:
  --buffer-m  : buffer (mètres) appliqué à la géométrie de la parcelle avant test
  --all-touched : affiche aussi une tentative mask(all_touched=True)
"""

import argparse
import os
import sys
from dataclasses import dataclass
from typing import Optional

import django
from django.contrib.gis.geos import GEOSGeometry, Polygon


@dataclass
class DebugResult:
    parcelle_id: int
    parcelle_srid: Optional[int]
    raster_crs: str
    raster_bounds: tuple
    raster_size: tuple
    geom_bounds: tuple
    geom_intersects: bool
    geom_within: bool
    mask_pixels: Optional[int] = None
    mask_shape: Optional[tuple] = None
    error: Optional[str] = None


def load_parcelle(parcelle_id: int):
    from api.models import TelepacParcelle

    return TelepacParcelle.objects.get(pk=parcelle_id)


def transform_geometry(geom: GEOSGeometry, target_srid: int) -> GEOSGeometry:
    if geom.srid != target_srid:
        return geom.transform(target_srid, clone=True)
    return geom


def main():
    parser = argparse.ArgumentParser(description="Debug overlap parcelle/tuile")
    parser.add_argument("--parcelle-id", type=int, required=True)
    parser.add_argument("--tuile", type=str, required=True, help="Chemin absolu du TIFF")
    parser.add_argument("--buffer-m", type=float, default=0.0, help="Buffer en mètres appliqué à la géométrie")
    parser.add_argument("--all-touched", action="store_true", help="Essaie mask(all_touched=True)")
    args = parser.parse_args()

    if not os.path.isabs(args.tuile):
        print("⚠️ Fournir un chemin absolu pour --tuile")
        sys.exit(1)

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    django.setup()

    result = DebugResult(
        parcelle_id=args.parcelle_id,
        parcelle_srid=None,
        raster_crs="",
        raster_bounds=(),
        raster_size=(),
        geom_bounds=(),
        geom_intersects=False,
        geom_within=False,
    )

    from rasterio.mask import mask
    import rasterio

    parcelle = load_parcelle(args.parcelle_id)
    geom = parcelle.geometry
    result.parcelle_srid = geom.srid

    with rasterio.open(args.tuile) as src:
        raster_crs = src.crs
        result.raster_crs = str(raster_crs)
        result.raster_bounds = src.bounds
        result.raster_size = (src.width, src.height)

        target_srid = raster_crs.to_epsg() if raster_crs else geom.srid
        if not target_srid:
            raise RuntimeError("CRS raster inconnu et parcelle sans SRID")

        geom_raster = transform_geometry(geom, target_srid)
        if args.buffer_m:
            geom_raster = geom_raster.buffer(args.buffer_m)

        result.geom_bounds = geom_raster.extent

        raster_poly = Polygon.from_bbox(result.raster_bounds)
        result.geom_intersects = geom_raster.intersects(raster_poly)
        result.geom_within = geom_raster.within(raster_poly)

        # Tentative de mask pour mesurer les pixels
        try:
            out_image, _ = mask(src, [geom_raster.geojson], crop=True, all_touched=args.all_touched)
            result.mask_shape = out_image.shape
            result.mask_pixels = int((out_image > 0).sum())
        except Exception as e:  # pragma: no cover - debug script
            result.error = str(e)

    print("=== Debug découpe tuile ===")
    print(f"Parcelle id         : {result.parcelle_id}")
    print(f"Parcelle SRID       : {result.parcelle_srid}")
    print(f"Raster CRS          : {result.raster_crs}")
    print(f"Raster bounds       : {tuple(round(v, 3) for v in result.raster_bounds)}")
    print(f"Raster size (px)    : {result.raster_size}")
    print(f"Geom bounds         : {tuple(round(v, 3) for v in result.geom_bounds)}")
    print(f"Intersects raster?  : {result.geom_intersects}")
    print(f"Within raster?      : {result.geom_within}")
    if result.mask_shape:
        print(f"Mask shape          : {result.mask_shape}")
    if result.mask_pixels is not None:
        print(f"Pixels non-nuls     : {result.mask_pixels}")
    if result.error:
        print(f"Mask error          : {result.error}")


if __name__ == "__main__":
    main()

