BEGIN;
ALTER TABLE production_lots ADD COLUMN line_id bigint REFERENCES production_lines(id);
CREATE INDEX production_lots_line_idx ON production_lots(line_id,id);
ALTER TABLE lot_events DROP CONSTRAINT lot_events_action_check;
ALTER TABLE lot_events ADD CONSTRAINT lot_events_action_check
    CHECK(action IN ('CREATE','MEMBER','STATE','SHIPMENT','LINE'));
CREATE TABLE console_extension_schema_version(version integer PRIMARY KEY CHECK(version=14));
INSERT INTO console_extension_schema_version VALUES(14);
REVOKE ALL ON console_extension_schema_version FROM PUBLIC;
COMMIT;
