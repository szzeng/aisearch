"""Read only the two coarse signals used in the V3-R2 photo trial."""

from photo_search.face import contract as face
from photo_search.geo.extract import GPS_PROCESSOR_ID
from photo_search.taken_time.contract import RULES_VERSION, RULES_VERSION_KEY


def _evening(civil_ms, offset, longitude):
    if civil_ms is None or offset is None or longitude is None or not -180 <= longitude <= 180:
        return False
    civil = (civil_ms % 86_400_000) / 3_600_000
    solar = (civil - offset / 60 + longitude / 15) % 24
    return 15.5 <= civil < 21 and 15.5 <= solar < 21


def read_context(db, asset_ids, keys):
    """Use the caller's bounded snapshot. Do not load faces, images or GPS tracks."""
    ids = tuple(asset_ids)
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    portraits, evenings = set(), set()
    if "T152" in keys:
        portraits = {
            i
            for (i,) in db.execute(
                f"""SELECT a.asset_id FROM assets a WHERE a.asset_id IN ({marks}) AND EXISTS(
                SELECT 1 FROM faces f JOIN artifacts ar ON ar.artifact_id=f.artifact_id
                WHERE f.asset_id=a.asset_id AND f.input_revision=a.sha256 AND ar.input_revision=a.sha256
                AND ar.processor_id=? AND ar.lifecycle_state='PUBLISHED' AND ar.artifact_type='structured'
                AND f.det_score>=0.8 AND f.face_pixels>=48 AND f.quality_state='OK'
                AND ((f.spec_revision=? AND ar.artifact_revision=?)
                  OR (f.spec_revision=? AND ar.artifact_revision=?)))""",
                (
                    *ids,
                    face.FACE_PROCESSOR_ID,
                    face.FACE_SPEC_REVISION,
                    face.FACE_ARTIFACT_REVISION,
                    face.FACE_DETAIL_SPEC_REVISION,
                    face.FACE_DETAIL_ARTIFACT_REVISION,
                ),
            )
        }
    if "T036" in keys:
        rows = db.execute(
            f"""SELECT a.asset_id,m.taken_at_sort,m.timezone_offset,g.longitude FROM assets a
            JOIN asset_metadata m USING(asset_id) JOIN asset_geo_facts g USING(asset_id)
            WHERE a.asset_id IN ({marks}) AND m.time_source='EXIF_ORIGINAL'
            AND m.time_confidence='HIGH' AND g.input_revision=a.sha256 AND g.status='VALID'
            AND g.source='EXIF_GPS' AND g.processor_id=?
            AND (SELECT value FROM metadata WHERE key=?)=?""",
            (*ids, GPS_PROCESSOR_ID, RULES_VERSION_KEY, str(RULES_VERSION)),
        )
        evenings = {i for i, civil, offset, lon in rows if _evening(civil, offset, lon)}
    return {i: (i in portraits, i in evenings) for i in ids}
