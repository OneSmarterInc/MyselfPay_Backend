CREATE TABLE IF NOT EXISTS myselfpay_main_data (
    record_key VARCHAR(64) PRIMARY KEY,
    entry_key TEXT UNIQUE,
    center_name TEXT,
    center_state TEXT NOT NULL,
    center_zip TEXT,
    center_address TEXT,
    center_website TEXT,
    center_email TEXT,
    center_phone_no TEXT,
    center_price TEXT,
    scraper_date TEXT
);
CREATE INDEX IF NOT EXISTS myselfpay_main_data_state ON myselfpay_main_data(center_state);
CREATE INDEX IF NOT EXISTS myselfpay_main_data_name ON myselfpay_main_data(center_name);
