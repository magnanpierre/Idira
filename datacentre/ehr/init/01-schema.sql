-- ---------------------------------------------------------------------------
--  The EHR database: a small, synthetic clinical schema. Runs once, when the
--  database volume is first created. Roles and passwords are NOT here: they
--  are created by infra/host/datacentre-up.sh with generated values, because
--  a password in a committed file is exactly what this demo argues against.
--
--  All names and values are synthetic. No real person, no real record.
-- ---------------------------------------------------------------------------

CREATE TABLE patients (
    patient_id   text PRIMARY KEY,           -- matches the FHIR Patient id
    display_name text NOT NULL,              -- synthetic, e.g. "Patient Alpha"
    birth_year   int  NOT NULL,
    ward         text NOT NULL
);

-- Written by the HL7 bridge (lab results arriving from the lab system).
CREATE TABLE lab_results (
    result_id    bigserial PRIMARY KEY,
    patient_id   text NOT NULL REFERENCES patients,
    test_code    text NOT NULL,
    value        numeric NOT NULL,
    unit         text NOT NULL,
    received_at  timestamptz NOT NULL DEFAULT now()
);

-- Read by the pharmacy sync (orders to dispense).
CREATE TABLE medication_orders (
    order_id     bigserial PRIMARY KEY,
    patient_id   text NOT NULL REFERENCES patients,
    medication   text NOT NULL,
    dose         text NOT NULL,
    status       text NOT NULL DEFAULT 'new',
    ordered_at   timestamptz NOT NULL DEFAULT now()
);

INSERT INTO patients (patient_id, display_name, birth_year, ward)
SELECT 'patient-' || (1000 + n),
       'Patient ' || (ARRAY['Alpha','Bravo','Charlie','Delta','Echo','Foxtrot','Golf','Hotel',
                            'India','Juliet','Kilo','Lima','Mike','November','Oscar','Papa',
                            'Quebec','Romeo','Sierra','Tango'])[n],
       1940 + (n * 3) % 60,
       (ARRAY['Cardiology','Oncology','Paediatrics','Emergency'])[1 + n % 4]
FROM generate_series(1, 20) AS n;

INSERT INTO medication_orders (patient_id, medication, dose)
SELECT 'patient-' || (1000 + 1 + n % 20),
       (ARRAY['Metformin','Atorvastatin','Lisinopril','Amoxicillin','Warfarin'])[1 + n % 5],
       (ARRAY['500 mg','20 mg','10 mg','250 mg','5 mg'])[1 + n % 5]
FROM generate_series(1, 40) AS n;
