-- Tag storage is inert until a later, explicitly authorized recognition task.
CREATE TABLE tags (
 tag_id INTEGER PRIMARY KEY AUTOINCREMENT, system_key TEXT UNIQUE,
 kind TEXT NOT NULL CHECK(kind IN ('SYSTEM','PERSONAL')),
 name TEXT NOT NULL CHECK(length(trim(name))>0), normalized_name TEXT NOT NULL CHECK(normalized_name<>''),
 category TEXT, sort_order INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
 definition_version INTEGER NOT NULL DEFAULT 1 CHECK(definition_version>0),
 member_version INTEGER NOT NULL DEFAULT 0 CHECK(member_version>=0),
 cover_asset_id INTEGER REFERENCES assets(asset_id) ON DELETE RESTRICT,
 CHECK((kind='SYSTEM' AND system_key IS NOT NULL AND category IS NOT NULL) OR (kind='PERSONAL' AND system_key IS NULL))
);
CREATE UNIQUE INDEX idx_tags_personal_name ON tags(normalized_name) WHERE kind='PERSONAL';
CREATE INDEX idx_tags_cover ON tags(cover_asset_id) WHERE cover_asset_id IS NOT NULL;
CREATE TABLE tag_rule_packages (
 package_id TEXT PRIMARY KEY NOT NULL CHECK(package_id<>''), rule_version TEXT NOT NULL CHECK(rule_version<>''),
 enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1))
);
CREATE TABLE tag_batches (
 batch_id TEXT PRIMARY KEY NOT NULL CHECK(batch_id<>''), package_id TEXT NOT NULL REFERENCES tag_rule_packages(package_id) ON DELETE RESTRICT,
 state TEXT NOT NULL CHECK(state IN ('STAGING','PUBLISHED','RETIRED','FAILED')),
 rule_version TEXT NOT NULL CHECK(rule_version<>''),
 space_id TEXT NOT NULL, generation_id TEXT NOT NULL, processor_id TEXT NOT NULL,
 UNIQUE(batch_id,package_id)
);
CREATE TABLE tag_rules (
 tag_id INTEGER PRIMARY KEY REFERENCES tags(tag_id) ON DELETE RESTRICT,
 package_id TEXT NOT NULL REFERENCES tag_rule_packages(package_id) ON DELETE RESTRICT,
 definition_version INTEGER NOT NULL CHECK(definition_version>0),
 published_batch_id TEXT,
 enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
 FOREIGN KEY(published_batch_id,package_id) REFERENCES tag_batches(batch_id,package_id) ON DELETE RESTRICT
);
CREATE INDEX idx_tag_rules_enabled ON tag_rules(tag_id) WHERE enabled=1;
CREATE TABLE tag_library_identity (singleton INTEGER PRIMARY KEY CHECK(singleton=1), identity TEXT NOT NULL UNIQUE);
INSERT INTO tag_library_identity VALUES (1,lower(hex(randomblob(16))));
CREATE TABLE tag_coverage (
 asset_id INTEGER NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
 package_id TEXT NOT NULL, batch_id TEXT NOT NULL, input_sha256 TEXT NOT NULL,
 artifact_id TEXT, confirmation_revision INTEGER,
 status TEXT NOT NULL CHECK(status IN ('COMPLETE','FAILED','MISSING')), error TEXT,
 PRIMARY KEY(asset_id,package_id,batch_id),
 FOREIGN KEY(batch_id,package_id) REFERENCES tag_batches(batch_id,package_id) ON DELETE CASCADE,
 CHECK(status<>'COMPLETE' OR (artifact_id IS NOT NULL AND confirmation_revision IS NOT NULL))
);
CREATE INDEX idx_tag_coverage_batch_status ON tag_coverage(batch_id,status,asset_id);
CREATE TABLE asset_tags (
 asset_id INTEGER NOT NULL REFERENCES assets(asset_id) ON DELETE RESTRICT,
 tag_id INTEGER NOT NULL REFERENCES tags(tag_id) ON DELETE RESTRICT,
 source TEXT NOT NULL CHECK(source IN ('USER','MACHINE')),
 decision TEXT NOT NULL CHECK(decision IN ('INCLUDE','EXCLUDE')), score REAL, batch_id TEXT REFERENCES tag_batches(batch_id) ON DELETE CASCADE,
 CHECK((source='USER' AND batch_id IS NULL AND score IS NULL) OR (source='MACHINE' AND batch_id IS NOT NULL AND decision='INCLUDE' AND score IS NOT NULL))
);
CREATE UNIQUE INDEX idx_asset_tags_user ON asset_tags(asset_id,tag_id) WHERE source='USER';
CREATE UNIQUE INDEX idx_asset_tags_machine ON asset_tags(asset_id,tag_id,batch_id) WHERE source='MACHINE';
CREATE INDEX idx_asset_tags_tag ON asset_tags(tag_id,source,batch_id,asset_id);
CREATE INDEX idx_asset_tags_asset ON asset_tags(asset_id,tag_id);
CREATE INDEX idx_asset_tags_batch ON asset_tags(batch_id) WHERE batch_id IS NOT NULL;
CREATE TABLE tag_requests (
 request_id TEXT PRIMARY KEY NOT NULL CHECK(request_id<>''), payload TEXT NOT NULL, result_version INTEGER NOT NULL
);
CREATE TRIGGER tag_machine_insert_guard BEFORE INSERT ON asset_tags
WHEN NEW.source='MACHINE' AND NOT EXISTS (
 SELECT 1 FROM tags t JOIN tag_rules r ON r.tag_id=t.tag_id
 JOIN tag_batches b ON b.batch_id=NEW.batch_id AND b.package_id=r.package_id
 WHERE t.tag_id=NEW.tag_id AND t.kind='SYSTEM')
BEGIN SELECT RAISE(ABORT,'machine tag requires matching system rule and batch'); END;
-- A correction replaces only a USER decision. Never let a batch adopt an
-- existing row, or move its decision to another photo or tag.
CREATE TRIGGER tag_identity_guard BEFORE UPDATE ON asset_tags
WHEN NEW.source IS NOT OLD.source OR NEW.asset_id IS NOT OLD.asset_id
 OR NEW.tag_id IS NOT OLD.tag_id OR NEW.batch_id IS NOT OLD.batch_id
BEGIN SELECT RAISE(ABORT,'tag association identity is immutable'); END;
INSERT INTO tags(system_key,kind,name,normalized_name,category,sort_order) VALUES
('T030','SYSTEM','山景','山景','自然风光',0),
('T027','SYSTEM','海边','海边','自然风光',1),
('T029','SYSTEM','河流','河流','自然风光',2),
('T028','SYSTEM','湖泊','湖泊','自然风光',3),
('T031','SYSTEM','森林','森林','自然风光',4),
('T033','SYSTEM','草地','草地','自然风光',5),
('T032','SYSTEM','瀑布','瀑布','自然风光',6),
('T034','SYSTEM','田园','田园','自然风光',7),
('T123','SYSTEM','日出','日出','天空与天气',8),
('T036','SYSTEM','日落','日落','天空与天气',9),
('T042','SYSTEM','霞光','霞光','天空与天气',10),
('T121','SYSTEM','云彩','云彩','天空与天气',11),
('T037','SYSTEM','夜景','夜景','天空与天气',12),
('T038','SYSTEM','星空','星空','天空与天气',13),
('T044','SYSTEM','月亮','月亮','天空与天气',14),
('T039','SYSTEM','雪景','雪景','天空与天气',15),
('T040','SYSTEM','彩虹','彩虹','天空与天气',16),
('T151','SYSTEM','城市','城市','城市与街景',17),
('T061','SYSTEM','建筑','建筑','城市与街景',18),
('T063','SYSTEM','街景','街景','城市与街景',19),
('T080','SYSTEM','公路','公路','城市与街景',20),
('T062','SYSTEM','桥梁','桥梁','城市与街景',21),
('T067','SYSTEM','公园','公园','城市与街景',22),
('T152','SYSTEM','人像','人像','人物',23),
('T002','SYSTEM','合影','合影','人物',24),
('T003','SYSTEM','自拍','自拍','人物',25),
('T004','SYSTEM','背影','背影','人物',26),
('T005','SYSTEM','剪影','剪影','人物',27),
('T053','SYSTEM','猫','猫','动植物',28),
('T054','SYSTEM','狗','狗','动植物',29),
('T055','SYSTEM','鸟','鸟','动植物',30),
('T153','SYSTEM','其他动物','其他动物','动植物',31),
('T046','SYSTEM','花卉','花卉','动植物',32),
('T154','SYSTEM','植物','植物','动植物',33),
('T082','SYSTEM','徒步登山','徒步登山','运动与户外',34),
('T083','SYSTEM','骑行','骑行','运动与户外',35),
('T081','SYSTEM','露营','露营','运动与户外',36),
('T155','SYSTEM','运动','运动','运动与户外',37),
('T099','SYSTEM','乐器','乐器','艺术与兴趣',38),
('T156','SYSTEM','演出','演出','艺术与兴趣',39),
('T100','SYSTEM','展览','展览','艺术与兴趣',40),
('T101','SYSTEM','绘画','绘画','艺术与兴趣',41),
('T157','SYSTEM','模型','模型','艺术与兴趣',42),
('T141','SYSTEM','静物','静物','艺术与兴趣',43),
('T144','SYSTEM','动漫','动漫','艺术与兴趣',44),
('T145','SYSTEM','游戏','游戏','艺术与兴趣',45),
('T016','SYSTEM','美食','美食','日常生活',46),
('T158','SYSTEM','饮品','饮品','日常生活',47),
('T026','SYSTEM','聚餐','聚餐','日常生活',48),
('T159','SYSTEM','居家','居家','日常生活',49),
('T160','SYSTEM','办公','办公','日常生活',50),
('T095','SYSTEM','聚会','聚会','日常生活',51),
('T089','SYSTEM','婚礼','婚礼','日常生活',52),
('T090','SYSTEM','生日','生日','日常生活',53),
('T071','SYSTEM','汽车','汽车','交通工具',54),
('T073','SYSTEM','火车','火车','交通工具',55),
('T072','SYSTEM','飞机','飞机','交通工具',56),
('T074','SYSTEM','船只','船只','交通工具',57),
('T075','SYSTEM','自行车','自行车','交通工具',58),
('T111','SYSTEM','截图','截图','截图与资料',59),
('T112','SYSTEM','聊天记录','聊天记录','截图与资料',60),
('T113','SYSTEM','文档','文档','截图与资料',61),
('T114','SYSTEM','票据','票据','截图与资料',62),
('T115','SYSTEM','二维码','二维码','截图与资料',63),
('T116','SYSTEM','海报','海报','截图与资料',64);
