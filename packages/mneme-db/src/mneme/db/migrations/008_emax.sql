-- Emax rows hold a percentage, while other rows hold a nanomolar value.
ALTER TABLE measurements
    ALTER COLUMN value_nm DROP NOT NULL;

ALTER TABLE measurements
    ADD CONSTRAINT measurements_value_or_emax
    CHECK (value_nm IS NOT NULL OR emax IS NOT NULL);
