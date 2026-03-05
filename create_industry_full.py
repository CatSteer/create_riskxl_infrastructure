#!/usr/bin/env python3
"""
Memory-efficient script to create Industry_full.parquet using SQLite for lookups.
"""

import csv
import os
import sqlite3
import tempfile
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

# S2 geometry
try:
    import s2sphere
    HAS_S2 = True
except ImportError:
    HAS_S2 = False


def compute_s2_cells(lat: float, lon: float) -> tuple:
    """Compute S2 cell IDs at level 19 and level 9."""
    if not HAS_S2:
        return (0, 0)
    latlng = s2sphere.LatLng.from_degrees(lat, lon)
    cell = s2sphere.CellId.from_lat_lng(latlng)
    s2_19 = cell.parent(19).id()
    s2_9 = cell.parent(9).id()
    return (s2_19, s2_9)


def find_psv_files(extract_dir: str, pattern: str) -> list:
    """Find PSV files matching pattern."""
    files = []
    for root, dirs, filenames in os.walk(extract_dir):
        for f in filenames:
            if pattern in f and f.endswith('.psv'):
                files.append(os.path.join(root, f))
    return sorted(files)


def build_sqlite_lookups(extract_dir: str, cache_dir: str, db_path: str):
    """Build SQLite database with all lookups."""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    # Create tables
    cur.execute('CREATE TABLE IF NOT EXISTS postcodes (gnaf TEXT PRIMARY KEY, postcode TEXT)')
    cur.execute('CREATE TABLE IF NOT EXISTS address_mb (gnaf TEXT PRIMARY KEY, mb_pid TEXT)')
    cur.execute('CREATE TABLE IF NOT EXISTS mb_codes (mb_pid TEXT PRIMARY KEY, mb_code TEXT)')
    cur.execute('CREATE TABLE IF NOT EXISTS mb_sa3 (mb_code TEXT PRIMARY KEY, sa3_code TEXT, sa3_name TEXT)')

    # Load postcodes from ADDRESS_DETAIL files
    print("Loading postcodes into SQLite...")
    postcode_files = find_psv_files(extract_dir, "ADDRESS_DETAIL")
    batch = []
    for f in postcode_files:
        with open(f, 'r', encoding='utf-8') as infile:
            reader = csv.reader(infile, delimiter='|')
            header = next(reader, None)
            if header:
                header_upper = [h.upper().strip() for h in header]
                try:
                    pid_idx = header_upper.index('ADDRESS_DETAIL_PID')
                    pc_idx = header_upper.index('POSTCODE')
                except ValueError:
                    continue
                for row in reader:
                    if len(row) > max(pid_idx, pc_idx):
                        gnaf = row[pid_idx].strip()
                        postcode = row[pc_idx].strip()
                        if gnaf and postcode:
                            batch.append((gnaf, postcode))
                            if len(batch) >= 100000:
                                cur.executemany('INSERT OR REPLACE INTO postcodes VALUES (?, ?)', batch)
                                batch = []
    if batch:
        cur.executemany('INSERT OR REPLACE INTO postcodes VALUES (?, ?)', batch)
    conn.commit()
    print(f"  Loaded postcodes")

    # Load address to mesh block mappings
    print("Loading address-to-MB mappings...")
    mb_files = find_psv_files(extract_dir, "ADDRESS_MESH_BLOCK_2021")
    batch = []
    for f in mb_files:
        with open(f, 'r', encoding='utf-8') as infile:
            reader = csv.reader(infile, delimiter='|')
            header = next(reader, None)
            if header:
                header_upper = [h.upper().strip() for h in header]
                try:
                    pid_idx = header_upper.index('ADDRESS_DETAIL_PID')
                    mb_idx = header_upper.index('MB_2021_PID')
                except ValueError:
                    continue
                for row in reader:
                    if len(row) > max(pid_idx, mb_idx):
                        gnaf = row[pid_idx].strip()
                        mb_pid = row[mb_idx].strip()
                        if gnaf and mb_pid:
                            batch.append((gnaf, mb_pid))
                            if len(batch) >= 100000:
                                cur.executemany('INSERT OR REPLACE INTO address_mb VALUES (?, ?)', batch)
                                batch = []
    if batch:
        cur.executemany('INSERT OR REPLACE INTO address_mb VALUES (?, ?)', batch)
    conn.commit()
    print(f"  Loaded address-to-MB mappings")

    # Load mesh block codes
    print("Loading MB codes...")
    mb_code_files = find_psv_files(extract_dir, "MB_2021")
    batch = []
    for f in mb_code_files:
        with open(f, 'r', encoding='utf-8') as infile:
            reader = csv.reader(infile, delimiter='|')
            header = next(reader, None)
            if header:
                header_upper = [h.upper().strip() for h in header]
                try:
                    pid_idx = header_upper.index('MB_2021_PID')
                    code_idx = header_upper.index('MB_2021_CODE')
                except ValueError:
                    continue
                for row in reader:
                    if len(row) > max(pid_idx, code_idx):
                        mb_pid = row[pid_idx].strip()
                        mb_code = row[code_idx].strip()
                        if mb_pid and mb_code:
                            batch.append((mb_pid, mb_code))
                            if len(batch) >= 100000:
                                cur.executemany('INSERT OR REPLACE INTO mb_codes VALUES (?, ?)', batch)
                                batch = []
    if batch:
        cur.executemany('INSERT OR REPLACE INTO mb_codes VALUES (?, ?)', batch)
    conn.commit()
    print(f"  Loaded MB codes")

    # Load MB to SA3 correspondence from ABS allocation file (Excel)
    print("Loading MB-to-SA3 correspondence...")
    alloc_dir = os.path.join(cache_dir, 'asgs_allocation')
    xlsx_file = os.path.join(alloc_dir, 'MB_2021_AUST.xlsx')
    if os.path.exists(xlsx_file):
        import openpyxl
        batch = []
        wb = openpyxl.load_workbook(xlsx_file, read_only=True, data_only=True)
        ws = wb.active
        headers = [cell.value for cell in next(ws.iter_rows(min_row=1, max_row=1))]
        mb_idx = headers.index('MB_CODE_2021')
        sa3_code_idx = headers.index('SA3_CODE_2021')
        sa3_name_idx = headers.index('SA3_NAME_2021')
        for row in ws.iter_rows(min_row=2, values_only=True):
            mb_code = str(row[mb_idx]) if row[mb_idx] else ''
            sa3_code = str(row[sa3_code_idx]) if row[sa3_code_idx] else ''
            sa3_name = str(row[sa3_name_idx]) if row[sa3_name_idx] else ''
            if mb_code and sa3_code:
                batch.append((mb_code, sa3_code, sa3_name))
                if len(batch) >= 100000:
                    cur.executemany('INSERT OR REPLACE INTO mb_sa3 VALUES (?, ?, ?)', batch)
                    batch = []
        wb.close()
        if batch:
            cur.executemany('INSERT OR REPLACE INTO mb_sa3 VALUES (?, ?, ?)', batch)
        conn.commit()
        print(f"  Loaded MB-to-SA3 from Excel")
    else:
        print(f"  WARNING: {xlsx_file} not found")

    # Create indexes
    print("Creating indexes...")
    cur.execute('CREATE INDEX IF NOT EXISTS idx_postcodes ON postcodes(gnaf)')
    cur.execute('CREATE INDEX IF NOT EXISTS idx_address_mb ON address_mb(gnaf)')
    cur.execute('CREATE INDEX IF NOT EXISTS idx_mb_codes ON mb_codes(mb_pid)')
    cur.execute('CREATE INDEX IF NOT EXISTS idx_mb_sa3 ON mb_sa3(mb_code)')
    conn.commit()

    conn.close()
    print("SQLite database ready")


def process_with_sqlite(extract_dir: str, cache_dir: str, output_path: str, db_path: str):
    """Process geocode files using SQLite lookups."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    geocode_files = find_psv_files(extract_dir, "ADDRESS_DEFAULT_GEOCODE")
    print(f"Found {len(geocode_files)} geocode files")

    # Schema for output
    schema = pa.schema([
        ('GNAF_NUM', pa.uint32()),
        ('GNAF', pa.string()),
        ('LATITUDE', pa.float64()),
        ('LONGITUDE', pa.float64()),
        ('POSTCODE', pa.string()),
        ('SA3_CODE', pa.string()),
        ('SA3_NAME', pa.string()),
        ('S2', pa.uint64()),
        ('S2_9', pa.uint64()),
    ])

    writer = pq.ParquetWriter(output_path, schema, compression='snappy')

    CHUNK_SIZE = 100000
    total_records = 0

    # Batch buffers
    gnaf_num_list = []
    gnaf_list = []
    lat_list = []
    lon_list = []
    postcode_list = []
    sa3_code_list = []
    sa3_name_list = []
    s2_list = []
    s2_9_list = []

    def flush_batch():
        nonlocal gnaf_num_list, gnaf_list, lat_list, lon_list
        nonlocal postcode_list, sa3_code_list, sa3_name_list, s2_list, s2_9_list
        if not gnaf_list:
            return
        batch = pa.record_batch([
            pa.array(gnaf_num_list, type=pa.uint32()),
            pa.array(gnaf_list, type=pa.string()),
            pa.array(lat_list, type=pa.float64()),
            pa.array(lon_list, type=pa.float64()),
            pa.array(postcode_list, type=pa.string()),
            pa.array(sa3_code_list, type=pa.string()),
            pa.array(sa3_name_list, type=pa.string()),
            pa.array(s2_list, type=pa.uint64()),
            pa.array(s2_9_list, type=pa.uint64()),
        ], schema=schema)
        writer.write_batch(batch)
        gnaf_num_list = []
        gnaf_list = []
        lat_list = []
        lon_list = []
        postcode_list = []
        sa3_code_list = []
        sa3_name_list = []
        s2_list = []
        s2_9_list = []

    for psv_file in geocode_files:
        state = os.path.basename(psv_file).split('_')[0].upper()
        print(f"  Processing {state}...")

        file_records = 0
        with open(psv_file, 'r', encoding='utf-8') as infile:
            reader = csv.reader(infile, delimiter='|')
            header = next(reader, None)
            if header:
                header_upper = [h.upper().strip() for h in header]
                try:
                    pid_idx = header_upper.index('ADDRESS_DETAIL_PID')
                    lat_idx = header_upper.index('LATITUDE')
                    lon_idx = header_upper.index('LONGITUDE')
                except ValueError:
                    pid_idx, lat_idx, lon_idx = 3, 6, 5

            for row in reader:
                if len(row) > max(pid_idx, lat_idx, lon_idx):
                    gnaf = row[pid_idx].strip()
                    lat_str = row[lat_idx].strip()
                    lon_str = row[lon_idx].strip()

                    if gnaf and lat_str and lon_str:
                        try:
                            lat = float(lat_str)
                            lon = float(lon_str)

                            # Lookup postcode
                            cur.execute('SELECT postcode FROM postcodes WHERE gnaf=?', (gnaf,))
                            r = cur.fetchone()
                            postcode = r['postcode'] if r else ''

                            # Lookup SA3 via MB
                            sa3_code = ''
                            sa3_name = ''
                            cur.execute('SELECT mb_pid FROM address_mb WHERE gnaf=?', (gnaf,))
                            r = cur.fetchone()
                            if r:
                                mb_pid = r['mb_pid']
                                cur.execute('SELECT mb_code FROM mb_codes WHERE mb_pid=?', (mb_pid,))
                                r2 = cur.fetchone()
                                if r2:
                                    mb_code = r2['mb_code']
                                    cur.execute('SELECT sa3_code, sa3_name FROM mb_sa3 WHERE mb_code=?', (mb_code,))
                                    r3 = cur.fetchone()
                                    if r3:
                                        sa3_code = r3['sa3_code']
                                        sa3_name = r3['sa3_name']

                            # Compute S2
                            s2_19, s2_9 = compute_s2_cells(lat, lon)

                            gnaf_num_list.append(total_records)
                            gnaf_list.append(gnaf)
                            lat_list.append(lat)
                            lon_list.append(lon)
                            postcode_list.append(postcode)
                            sa3_code_list.append(sa3_code)
                            sa3_name_list.append(sa3_name)
                            s2_list.append(s2_19)
                            s2_9_list.append(s2_9)

                            file_records += 1
                            total_records += 1

                            if len(gnaf_list) >= CHUNK_SIZE:
                                flush_batch()
                        except ValueError:
                            pass

        print(f"    Processed {file_records:,} records")

    flush_batch()
    writer.close()
    conn.close()

    return total_records


def main():
    cache_dir = './gnaf_cache'
    extract_dir = os.path.join(cache_dir, 'gnaf_extracted')
    output_path = 'Industry_full.parquet'
    db_path = os.path.join(cache_dir, 'lookups.db')

    print("="*60)
    print("Creating Industry_full.parquet (memory-efficient)")
    print("="*60)

    # Build SQLite if needed
    if not os.path.exists(db_path):
        print("\nBuilding SQLite lookup database...")
        build_sqlite_lookups(extract_dir, cache_dir, db_path)
    else:
        print(f"\nUsing existing SQLite database: {db_path}")

    # Process
    print("\nProcessing geocode files...")
    total = process_with_sqlite(extract_dir, cache_dir, output_path, db_path)

    print(f"\n{'='*60}")
    print(f"SUCCESS: Created {output_path}")
    print(f"Total records: {total:,}")
    print(f"{'='*60}")


if __name__ == '__main__':
    main()
