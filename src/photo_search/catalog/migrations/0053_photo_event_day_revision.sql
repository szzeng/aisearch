-- Event input tracking only; existing global revisions retain their semantics.
-- No historical rows are inferred. A new tracking generation requires cache validation.
CREATE TABLE photo_event_tracking (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    generation TEXT NOT NULL CHECK(length(generation)=32),
    revision INTEGER NOT NULL CHECK(revision>=0)
);
INSERT INTO photo_event_tracking VALUES(1,lower(hex(randomblob(16))),0);
CREATE TABLE photo_event_day_revision (
    day INTEGER PRIMARY KEY CHECK(day>=0),
    revision INTEGER NOT NULL CHECK(revision>0)
);
CREATE INDEX idx_photo_event_day_revision ON photo_event_day_revision(revision,day);

-- Human ignore/keep decisions affect presentation and dedup, not day scanning.
CREATE TABLE photo_event_decision_revision (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    revision INTEGER NOT NULL CHECK(revision>=0)
);
INSERT INTO photo_event_decision_revision VALUES(1,0);
CREATE TABLE photo_event_decision_day_revision (
    day INTEGER PRIMARY KEY CHECK(day>=0),
    revision INTEGER NOT NULL CHECK(revision>0)
);
CREATE INDEX idx_photo_event_decision_day_revision ON photo_event_decision_day_revision(revision,day);
CREATE TRIGGER trg_event_decision_insert AFTER INSERT ON metadata
WHEN (NEW.key GLOB 'photo_event_ignored_v1:*' OR NEW.key GLOB 'photo_event_kept_v1:*')
BEGIN
    UPDATE photo_event_decision_revision SET revision=revision+1 WHERE singleton=1 AND (NEW.key GLOB 'photo_event_ignored_v1:*' OR NEW.key GLOB 'photo_event_kept_v1:*') AND (1);
    INSERT INTO photo_event_decision_day_revision(day,revision)
      SELECT CAST(substr(NEW.key,instr(NEW.key,':')+1) AS INTEGER)/86400000,revision FROM photo_event_decision_revision WHERE singleton=1 AND (NEW.key GLOB 'photo_event_ignored_v1:*' OR NEW.key GLOB 'photo_event_kept_v1:*') AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_decision_delete BEFORE DELETE ON metadata
WHEN (OLD.key GLOB 'photo_event_ignored_v1:*' OR OLD.key GLOB 'photo_event_kept_v1:*')
BEGIN
    UPDATE photo_event_decision_revision SET revision=revision+1 WHERE singleton=1 AND (OLD.key GLOB 'photo_event_ignored_v1:*' OR OLD.key GLOB 'photo_event_kept_v1:*') AND (1);
    INSERT INTO photo_event_decision_day_revision(day,revision)
      SELECT CAST(substr(OLD.key,instr(OLD.key,':')+1) AS INTEGER)/86400000,revision FROM photo_event_decision_revision WHERE singleton=1 AND (OLD.key GLOB 'photo_event_ignored_v1:*' OR OLD.key GLOB 'photo_event_kept_v1:*') AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_decision_update AFTER UPDATE OF key,value ON metadata
WHEN (OLD.key IS NOT NEW.key OR OLD.value IS NOT NEW.value) AND ((OLD.key GLOB 'photo_event_ignored_v1:*' OR OLD.key GLOB 'photo_event_kept_v1:*') OR (NEW.key GLOB 'photo_event_ignored_v1:*' OR NEW.key GLOB 'photo_event_kept_v1:*'))
BEGIN
    UPDATE photo_event_decision_revision SET revision=revision+1 WHERE singleton=1 AND (OLD.key GLOB 'photo_event_ignored_v1:*' OR OLD.key GLOB 'photo_event_kept_v1:*') AND (1);
    INSERT INTO photo_event_decision_day_revision(day,revision)
      SELECT CAST(substr(OLD.key,instr(OLD.key,':')+1) AS INTEGER)/86400000,revision FROM photo_event_decision_revision WHERE singleton=1 AND (OLD.key GLOB 'photo_event_ignored_v1:*' OR OLD.key GLOB 'photo_event_kept_v1:*') AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
    UPDATE photo_event_decision_revision SET revision=revision+1 WHERE singleton=1 AND (NEW.key GLOB 'photo_event_ignored_v1:*' OR NEW.key GLOB 'photo_event_kept_v1:*') AND (NOT (OLD.key GLOB 'photo_event_ignored_v1:*' OR OLD.key GLOB 'photo_event_kept_v1:*') OR CAST(substr(OLD.key,instr(OLD.key,':')+1) AS INTEGER)/86400000 IS NOT CAST(substr(NEW.key,instr(NEW.key,':')+1) AS INTEGER)/86400000);
    INSERT INTO photo_event_decision_day_revision(day,revision)
      SELECT CAST(substr(NEW.key,instr(NEW.key,':')+1) AS INTEGER)/86400000,revision FROM photo_event_decision_revision WHERE singleton=1 AND (NEW.key GLOB 'photo_event_ignored_v1:*' OR NEW.key GLOB 'photo_event_kept_v1:*') AND (NOT (OLD.key GLOB 'photo_event_ignored_v1:*' OR OLD.key GLOB 'photo_event_kept_v1:*') OR CAST(substr(OLD.key,instr(OLD.key,':')+1) AS INTEGER)/86400000 IS NOT CAST(substr(NEW.key,instr(NEW.key,':')+1) AS INTEGER)/86400000)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_time_insert AFTER INSERT ON asset_effective_times
WHEN 1
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND NEW.effective_time_source='CAPTURE' AND (1);
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT NEW.effective_time_sort / 86400000,revision FROM photo_event_tracking WHERE singleton=1 AND NEW.effective_time_source='CAPTURE' AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_time_delete BEFORE DELETE ON asset_effective_times
WHEN 1
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND OLD.effective_time_source='CAPTURE' AND (1);
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT OLD.effective_time_sort / 86400000,revision FROM photo_event_tracking WHERE singleton=1 AND OLD.effective_time_source='CAPTURE' AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_time_update AFTER UPDATE OF asset_id,effective_time_sort,effective_time_source ON asset_effective_times
WHEN OLD.asset_id IS NOT NEW.asset_id OR OLD.effective_time_sort IS NOT NEW.effective_time_sort OR OLD.effective_time_source IS NOT NEW.effective_time_source
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND OLD.effective_time_source='CAPTURE' AND (1);
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT OLD.effective_time_sort / 86400000,revision FROM photo_event_tracking WHERE singleton=1 AND OLD.effective_time_source='CAPTURE' AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND NEW.effective_time_source='CAPTURE' AND (OLD.effective_time_source IS NOT 'CAPTURE' OR OLD.effective_time_sort / 86400000 IS NOT NEW.effective_time_sort / 86400000);
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT NEW.effective_time_sort / 86400000,revision FROM photo_event_tracking WHERE singleton=1 AND NEW.effective_time_source='CAPTURE' AND (OLD.effective_time_source IS NOT 'CAPTURE' OR OLD.effective_time_sort / 86400000 IS NOT NEW.effective_time_sort / 86400000)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_asset_update AFTER UPDATE OF state,sha256 ON assets
WHEN OLD.state IS NOT NEW.state OR OLD.sha256 IS NOT NEW.sha256
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE' AND (1));
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE' AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_asset_delete BEFORE DELETE ON assets
WHEN 1
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE' AND (1));
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE' AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

-- Inspect at most 400 other PRESENT paths. If none qualifies within the bound,
-- conservatively mark the day; never scan an unbounded path fanout in a write.
CREATE TRIGGER trg_event_location_insert AFTER INSERT ON file_locations
WHEN (NEW.availability='PRESENT' AND ((LOWER(SUBSTR(NEW.relative_path,-4)) IN ('.3fr','.ari','.arw','.bay','.bmp','.cap','.cr2','.cr3','.dcr','.dcs','.dng','.drf','.erf','.fff','.gif','.gpr','.hif','.ico','.iiq','.j2k','.jp2','.jpe','.jpf','.jpg','.jpx','.jxl','.k25','.kdc','.mdc','.mef','.mos','.mpo','.mrw','.nef','.nrw','.obm','.orf','.pbm','.pef','.pgm','.png','.ppm','.psd','.ptx','.pxn','.raf','.raw','.rw2','.rwl','.rwz','.sr2','.srf','.srw','.svg','.tga','.tif','.x3f') OR LOWER(SUBSTR(NEW.relative_path,-5)) IN ('.avif','.heic','.heif','.jfif','.jpeg','.tiff','.webp')) OR LOWER(SUBSTR(NEW.relative_path,-4))='.mp4')) AND NOT EXISTS(SELECT 1 FROM (SELECT relative_path FROM file_locations INDEXED BY idx_file_locations_present_asset WHERE asset_id=NEW.asset_id AND availability='PRESENT' AND location_id<>NEW.location_id LIMIT 400) p WHERE ((LOWER(SUBSTR(p.relative_path,-4)) IN ('.3fr','.ari','.arw','.bay','.bmp','.cap','.cr2','.cr3','.dcr','.dcs','.dng','.drf','.erf','.fff','.gif','.gpr','.hif','.ico','.iiq','.j2k','.jp2','.jpe','.jpf','.jpg','.jpx','.jxl','.k25','.kdc','.mdc','.mef','.mos','.mpo','.mrw','.nef','.nrw','.obm','.orf','.pbm','.pef','.pgm','.png','.ppm','.psd','.ptx','.pxn','.raf','.raw','.rw2','.rwl','.rwz','.sr2','.srf','.srw','.svg','.tga','.tif','.x3f') OR LOWER(SUBSTR(p.relative_path,-5)) IN ('.avif','.heic','.heif','.jfif','.jpeg','.tiff','.webp')) OR LOWER(SUBSTR(p.relative_path,-4))='.mp4'))
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE');
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE'
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_location_delete BEFORE DELETE ON file_locations
WHEN (OLD.availability='PRESENT' AND ((LOWER(SUBSTR(OLD.relative_path,-4)) IN ('.3fr','.ari','.arw','.bay','.bmp','.cap','.cr2','.cr3','.dcr','.dcs','.dng','.drf','.erf','.fff','.gif','.gpr','.hif','.ico','.iiq','.j2k','.jp2','.jpe','.jpf','.jpg','.jpx','.jxl','.k25','.kdc','.mdc','.mef','.mos','.mpo','.mrw','.nef','.nrw','.obm','.orf','.pbm','.pef','.pgm','.png','.ppm','.psd','.ptx','.pxn','.raf','.raw','.rw2','.rwl','.rwz','.sr2','.srf','.srw','.svg','.tga','.tif','.x3f') OR LOWER(SUBSTR(OLD.relative_path,-5)) IN ('.avif','.heic','.heif','.jfif','.jpeg','.tiff','.webp')) OR LOWER(SUBSTR(OLD.relative_path,-4))='.mp4')) AND NOT EXISTS(SELECT 1 FROM (SELECT relative_path FROM file_locations INDEXED BY idx_file_locations_present_asset WHERE asset_id=OLD.asset_id AND availability='PRESENT' AND location_id<>OLD.location_id LIMIT 400) p WHERE ((LOWER(SUBSTR(p.relative_path,-4)) IN ('.3fr','.ari','.arw','.bay','.bmp','.cap','.cr2','.cr3','.dcr','.dcs','.dng','.drf','.erf','.fff','.gif','.gpr','.hif','.ico','.iiq','.j2k','.jp2','.jpe','.jpf','.jpg','.jpx','.jxl','.k25','.kdc','.mdc','.mef','.mos','.mpo','.mrw','.nef','.nrw','.obm','.orf','.pbm','.pef','.pgm','.png','.ppm','.psd','.ptx','.pxn','.raf','.raw','.rw2','.rwl','.rwz','.sr2','.srf','.srw','.svg','.tga','.tif','.x3f') OR LOWER(SUBSTR(p.relative_path,-5)) IN ('.avif','.heic','.heif','.jfif','.jpeg','.tiff','.webp')) OR LOWER(SUBSTR(p.relative_path,-4))='.mp4'))
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE');
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE'
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_location_update_old AFTER UPDATE OF asset_id,availability,relative_path ON file_locations
WHEN (OLD.availability='PRESENT' AND ((LOWER(SUBSTR(OLD.relative_path,-4)) IN ('.3fr','.ari','.arw','.bay','.bmp','.cap','.cr2','.cr3','.dcr','.dcs','.dng','.drf','.erf','.fff','.gif','.gpr','.hif','.ico','.iiq','.j2k','.jp2','.jpe','.jpf','.jpg','.jpx','.jxl','.k25','.kdc','.mdc','.mef','.mos','.mpo','.mrw','.nef','.nrw','.obm','.orf','.pbm','.pef','.pgm','.png','.ppm','.psd','.ptx','.pxn','.raf','.raw','.rw2','.rwl','.rwz','.sr2','.srf','.srw','.svg','.tga','.tif','.x3f') OR LOWER(SUBSTR(OLD.relative_path,-5)) IN ('.avif','.heic','.heif','.jfif','.jpeg','.tiff','.webp')) OR LOWER(SUBSTR(OLD.relative_path,-4))='.mp4')) AND (OLD.asset_id IS NOT NEW.asset_id OR NOT (NEW.availability='PRESENT' AND ((LOWER(SUBSTR(NEW.relative_path,-4)) IN ('.3fr','.ari','.arw','.bay','.bmp','.cap','.cr2','.cr3','.dcr','.dcs','.dng','.drf','.erf','.fff','.gif','.gpr','.hif','.ico','.iiq','.j2k','.jp2','.jpe','.jpf','.jpg','.jpx','.jxl','.k25','.kdc','.mdc','.mef','.mos','.mpo','.mrw','.nef','.nrw','.obm','.orf','.pbm','.pef','.pgm','.png','.ppm','.psd','.ptx','.pxn','.raf','.raw','.rw2','.rwl','.rwz','.sr2','.srf','.srw','.svg','.tga','.tif','.x3f') OR LOWER(SUBSTR(NEW.relative_path,-5)) IN ('.avif','.heic','.heif','.jfif','.jpeg','.tiff','.webp')) OR LOWER(SUBSTR(NEW.relative_path,-4))='.mp4'))) AND NOT EXISTS(SELECT 1 FROM (SELECT relative_path FROM file_locations INDEXED BY idx_file_locations_present_asset WHERE asset_id=OLD.asset_id AND availability='PRESENT' AND location_id<>NEW.location_id LIMIT 400) p WHERE ((LOWER(SUBSTR(p.relative_path,-4)) IN ('.3fr','.ari','.arw','.bay','.bmp','.cap','.cr2','.cr3','.dcr','.dcs','.dng','.drf','.erf','.fff','.gif','.gpr','.hif','.ico','.iiq','.j2k','.jp2','.jpe','.jpf','.jpg','.jpx','.jxl','.k25','.kdc','.mdc','.mef','.mos','.mpo','.mrw','.nef','.nrw','.obm','.orf','.pbm','.pef','.pgm','.png','.ppm','.psd','.ptx','.pxn','.raf','.raw','.rw2','.rwl','.rwz','.sr2','.srf','.srw','.svg','.tga','.tif','.x3f') OR LOWER(SUBSTR(p.relative_path,-5)) IN ('.avif','.heic','.heif','.jfif','.jpeg','.tiff','.webp')) OR LOWER(SUBSTR(p.relative_path,-4))='.mp4'))
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE');
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE'
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_location_update_new AFTER UPDATE OF asset_id,availability,relative_path ON file_locations
WHEN (NEW.availability='PRESENT' AND ((LOWER(SUBSTR(NEW.relative_path,-4)) IN ('.3fr','.ari','.arw','.bay','.bmp','.cap','.cr2','.cr3','.dcr','.dcs','.dng','.drf','.erf','.fff','.gif','.gpr','.hif','.ico','.iiq','.j2k','.jp2','.jpe','.jpf','.jpg','.jpx','.jxl','.k25','.kdc','.mdc','.mef','.mos','.mpo','.mrw','.nef','.nrw','.obm','.orf','.pbm','.pef','.pgm','.png','.ppm','.psd','.ptx','.pxn','.raf','.raw','.rw2','.rwl','.rwz','.sr2','.srf','.srw','.svg','.tga','.tif','.x3f') OR LOWER(SUBSTR(NEW.relative_path,-5)) IN ('.avif','.heic','.heif','.jfif','.jpeg','.tiff','.webp')) OR LOWER(SUBSTR(NEW.relative_path,-4))='.mp4')) AND (OLD.asset_id IS NOT NEW.asset_id OR NOT (OLD.availability='PRESENT' AND ((LOWER(SUBSTR(OLD.relative_path,-4)) IN ('.3fr','.ari','.arw','.bay','.bmp','.cap','.cr2','.cr3','.dcr','.dcs','.dng','.drf','.erf','.fff','.gif','.gpr','.hif','.ico','.iiq','.j2k','.jp2','.jpe','.jpf','.jpg','.jpx','.jxl','.k25','.kdc','.mdc','.mef','.mos','.mpo','.mrw','.nef','.nrw','.obm','.orf','.pbm','.pef','.pgm','.png','.ppm','.psd','.ptx','.pxn','.raf','.raw','.rw2','.rwl','.rwz','.sr2','.srf','.srw','.svg','.tga','.tif','.x3f') OR LOWER(SUBSTR(OLD.relative_path,-5)) IN ('.avif','.heic','.heif','.jfif','.jpeg','.tiff','.webp')) OR LOWER(SUBSTR(OLD.relative_path,-4))='.mp4'))) AND NOT EXISTS(SELECT 1 FROM (SELECT relative_path FROM file_locations INDEXED BY idx_file_locations_present_asset WHERE asset_id=NEW.asset_id AND availability='PRESENT' AND location_id<>NEW.location_id LIMIT 400) p WHERE ((LOWER(SUBSTR(p.relative_path,-4)) IN ('.3fr','.ari','.arw','.bay','.bmp','.cap','.cr2','.cr3','.dcr','.dcs','.dng','.drf','.erf','.fff','.gif','.gpr','.hif','.ico','.iiq','.j2k','.jp2','.jpe','.jpf','.jpg','.jpx','.jxl','.k25','.kdc','.mdc','.mef','.mos','.mpo','.mrw','.nef','.nrw','.obm','.orf','.pbm','.pef','.pgm','.png','.ppm','.psd','.ptx','.pxn','.raf','.raw','.rw2','.rwl','.rwz','.sr2','.srf','.srw','.svg','.tga','.tif','.x3f') OR LOWER(SUBSTR(p.relative_path,-5)) IN ('.avif','.heic','.heif','.jfif','.jpeg','.tiff','.webp')) OR LOWER(SUBSTR(p.relative_path,-4))='.mp4'))
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE');
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE'
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_geo_insert AFTER INSERT ON asset_geo_facts
WHEN 1
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE' AND (1));
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE' AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_geo_delete BEFORE DELETE ON asset_geo_facts
WHEN 1
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE' AND (1));
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE' AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_geo_update AFTER UPDATE OF asset_id,input_revision,status,datum_status,latitude,longitude ON asset_geo_facts
WHEN OLD.asset_id IS NOT NEW.asset_id OR OLD.input_revision IS NOT NEW.input_revision OR OLD.status IS NOT NEW.status OR OLD.datum_status IS NOT NEW.datum_status OR OLD.latitude IS NOT NEW.latitude OR OLD.longitude IS NOT NEW.longitude
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE' AND (1));
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE' AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE' AND (OLD.asset_id IS NOT NEW.asset_id));
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE' AND (OLD.asset_id IS NOT NEW.asset_id)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_video_insert AFTER INSERT ON asset_video_metadata
WHEN 1
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE' AND (1));
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE' AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_video_delete BEFORE DELETE ON asset_video_metadata
WHEN 1
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE' AND (1));
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE' AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;

CREATE TRIGGER trg_event_video_update AFTER UPDATE OF asset_id,input_revision,probe_status,geo_status,datum_status,latitude,longitude ON asset_video_metadata
WHEN OLD.asset_id IS NOT NEW.asset_id OR OLD.input_revision IS NOT NEW.input_revision OR OLD.probe_status IS NOT NEW.probe_status OR OLD.geo_status IS NOT NEW.geo_status OR OLD.datum_status IS NOT NEW.datum_status OR OLD.latitude IS NOT NEW.latitude OR OLD.longitude IS NOT NEW.longitude
BEGIN
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE' AND (1));
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=OLD.asset_id AND e.effective_time_source='CAPTURE' AND (1)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
    UPDATE photo_event_tracking SET revision=revision+1 WHERE singleton=1 AND EXISTS(SELECT 1 FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE' AND (OLD.asset_id IS NOT NEW.asset_id));
    INSERT INTO photo_event_day_revision(day,revision)
      SELECT e.effective_time_sort / 86400000,(SELECT revision FROM photo_event_tracking WHERE singleton=1)
      FROM asset_effective_times e WHERE e.asset_id=NEW.asset_id AND e.effective_time_source='CAPTURE' AND (OLD.asset_id IS NOT NEW.asset_id)
      ON CONFLICT(day) DO UPDATE SET revision=excluded.revision;
END;
