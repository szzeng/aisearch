CREATE INDEX idx_face_outbox_revision ON face_index_outbox(space_id, face_id, generation_id, projection_revision);
CREATE INDEX idx_face_outbox_unfinished_generation ON face_index_outbox(generation_id, created_at, event_id) WHERE state IN ('PENDING','IN_FLIGHT');
