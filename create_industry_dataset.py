#!/usr/bin/env python3
"""
Create Industry dataset from Australian Government PSMA G-NAF data.

This script downloads the G-NAF (Geocoded National Address File) from data.gov.au
and extracts a simplified dataset containing:
- GNAF: The unique address identifier (ADDRESS_DETAIL_PID)
- LATITUDE: Geographic latitude coordinate
- LONGITUDE: Geographic longitude coordinate
- POSTCODE: Australian postcode
- MB_2021_CODE: 2021 Census Mesh Block code
- SA3_CODE: Statistical Area Level 3 code (2021 ASGS)
- SA3_NAME: Statistical Area Level 3 name
- S2: S2 cell ID at level 19
- S2_9: S2 cell ID at level 9

Data Sources:
- Geoscape G-NAF via data.gov.au
- ABS ASGS 2021 Mesh Block to SA3 correspondence

License: Creative Commons Attribution 4.0 (with EULA restrictions)
Attribution:
- G-NAF © Geoscape Australia licensed by the Commonwealth of Australia
- ABS data © Commonwealth of Australia
"""

import os
import sys
import zipfile
import csv
import urllib.request
import tempfile
import shutil
from pathlib import Path
from typing import Optional, Dict, Tuple

import pyarrow as pa
import pyarrow.parquet as pq
import s2sphere

# G-NAF download URL (February 2026 release, GDA2020 datum)
GNAF_URL = "https://data.gov.au/data/dataset/19432f89-dc3a-4ef3-b943-5326ef1dbecc/resource/5be5278c-fe66-459e-845a-bea553f46b4b/download/g-naf_feb26_allstates_gda2020_psv_1022.zip"

# Alternative: GDA94 datum
GNAF_URL_GDA94 = "https://data.gov.au/data/dataset/19432f89-dc3a-4ef3-b943-5326ef1dbecc/resource/43e3933b-078b-4a65-8e42-ebd653e3f8df/download/g-naf_feb26_allstates_gda94_psv_1022.zip"

# ABS ASGS 2021 Allocation Files (contains mesh block to SA3 mappings)
# Downloaded from data.gov.au
ABS_ALLOCATION_FILES_URL = "https://data.gov.au/data/dataset/4c9dbd2f-5706-4c89-aeb8-689ccc3ca290/resource/b0c00ec8-4232-4eb5-bf19-45c944c336de/download/asgs-edition-3-2021-allocation-files.zip"

# Output file
OUTPUT_FILE = "Industry.parquet"

# Australian state codes
STATES = ["ACT", "NSW", "NT", "OT", "QLD", "SA", "TAS", "VIC", "WA"]


def download_with_progress(url: str, dest_path: str, description: str = "file") -> None:
    """Download a file with progress indication."""
    print(f"Downloading {description}...")
    print(f"URL: {url}")

    def progress_hook(block_num, block_size, total_size):
        downloaded = block_num * block_size
        if total_size > 0:
            percent = min(100, downloaded * 100 / total_size)
            mb_downloaded = downloaded / (1024 * 1024)
            mb_total = total_size / (1024 * 1024)
            sys.stdout.write(f"\rProgress: {percent:.1f}% ({mb_downloaded:.1f}/{mb_total:.1f} MB)")
            sys.stdout.flush()

    urllib.request.urlretrieve(url, dest_path, progress_hook)
    print("\nDownload complete!")


def load_abs_mb_correspondence(cache_dir: str) -> Dict[str, Tuple[str, str]]:
    """
    Load ABS Mesh Block to SA3 correspondence data from allocation files.

    Returns:
        Dict mapping MB_2021_CODE to (SA3_CODE, SA3_NAME)
    """
    zip_path = os.path.join(cache_dir, "asgs-allocation-files.zip")
    extract_dir = os.path.join(cache_dir, "asgs_allocation")

    # Download if not cached
    if not os.path.exists(zip_path):
        download_with_progress(ABS_ALLOCATION_FILES_URL, zip_path,
                              "ABS ASGS allocation files (~264 MB)")

    # Extract if not already extracted
    if not os.path.exists(extract_dir) or not os.listdir(extract_dir):
        print("Extracting ABS allocation files...")
        os.makedirs(extract_dir, exist_ok=True)
        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
            zip_ref.extractall(extract_dir)
        print("Extraction complete!")

    # Find the MB_2021_AUST file (could be .csv or .xlsx)
    mb_file = None
    for root, dirs, files in os.walk(extract_dir):
        for f in files:
            if 'MB_2021_AUST' in f and f.endswith('.csv'):
                mb_file = os.path.join(root, f)
                break
        if mb_file:
            break

    if not mb_file:
        # Try xlsx if csv not found
        for root, dirs, files in os.walk(extract_dir):
            for f in files:
                if 'MB_2021_AUST' in f and f.endswith('.xlsx'):
                    mb_file = os.path.join(root, f)
                    break
            if mb_file:
                break

    if not mb_file:
        print("WARNING: Could not find MB_2021_AUST allocation file")
        print("  SA3 information will not be available")
        return {}

    print(f"Loading ABS Mesh Block to SA3 correspondence from {os.path.basename(mb_file)}...")
    mb_to_sa3: Dict[str, Tuple[str, str]] = {}

    if mb_file.endswith('.csv'):
        with open(mb_file, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                mb_code = row.get('MB_CODE_2021', '').strip()
                sa3_code = row.get('SA3_CODE_2021', '').strip()
                sa3_name = row.get('SA3_NAME_2021', '').strip()
                if mb_code and sa3_code:
                    mb_to_sa3[mb_code] = (sa3_code, sa3_name)
    elif mb_file.endswith('.xlsx'):
        # Use pyarrow to read xlsx if available, otherwise use csv fallback
        import subprocess
        csv_path = mb_file.replace('.xlsx', '_converted.csv')
        if not os.path.exists(csv_path):
            # Try to convert using pandas if available
            try:
                import pandas as pd
                df = pd.read_excel(mb_file)
                df.to_csv(csv_path, index=False)
            except ImportError:
                print("WARNING: pandas not available to read xlsx file")
                return {}

        with open(csv_path, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                mb_code = row.get('MB_CODE_2021', '').strip()
                sa3_code = row.get('SA3_CODE_2021', '').strip()
                sa3_name = row.get('SA3_NAME_2021', '').strip()
                if mb_code and sa3_code:
                    mb_to_sa3[mb_code] = (sa3_code, sa3_name)

    print(f"  Loaded {len(mb_to_sa3):,} mesh block to SA3 mappings")
    return mb_to_sa3


def extract_gnaf_data(zip_path: str, extract_dir: str) -> None:
    """Extract the G-NAF zip file."""
    print(f"Extracting G-NAF data to {extract_dir}...")
    with zipfile.ZipFile(zip_path, 'r') as zip_ref:
        zip_ref.extractall(extract_dir)
    print("Extraction complete!")


def find_psv_files(base_dir: str, pattern: str) -> list:
    """Find PSV files matching a pattern in the extracted directory."""
    files = []
    for root, dirs, filenames in os.walk(base_dir):
        for filename in filenames:
            if pattern in filename.upper() and filename.endswith('.psv'):
                files.append(os.path.join(root, filename))
    return sorted(files)


def compute_s2_cells(lat: float, lon: float) -> Tuple[int, int]:
    """
    Compute S2 cell IDs at level 19 and level 9 for a given lat/lon.

    Args:
        lat: Latitude in degrees
        lon: Longitude in degrees

    Returns:
        Tuple of (s2_level_19_id, s2_level_9_id) as integers
    """
    latlng = s2sphere.LatLng.from_degrees(lat, lon)
    cell_19 = s2sphere.CellId.from_lat_lng(latlng).parent(19)
    cell_9 = cell_19.parent(9)
    return cell_19.id(), cell_9.id()


def load_postcodes(extract_dir: str) -> Dict[str, str]:
    """
    Load postcodes from ADDRESS_DETAIL PSV files.

    Returns:
        Dict mapping ADDRESS_DETAIL_PID to POSTCODE
    """
    print("Loading postcodes from ADDRESS_DETAIL files...")
    postcode_files = find_psv_files(extract_dir, "ADDRESS_DETAIL")

    postcodes: Dict[str, str] = {}
    for psv_file in postcode_files:
        with open(psv_file, 'r', encoding='utf-8') as f:
            reader = csv.reader(f, delimiter='|')
            header = next(reader, None)
            if header:
                header_upper = [h.upper().strip() for h in header]
                try:
                    pid_idx = header_upper.index('ADDRESS_DETAIL_PID')
                    postcode_idx = header_upper.index('POSTCODE')
                except ValueError:
                    pid_idx = 0
                    postcode_idx = 26

                for row in reader:
                    if len(row) > max(pid_idx, postcode_idx):
                        pid = row[pid_idx].strip()
                        postcode = row[postcode_idx].strip()
                        if pid and postcode:
                            postcodes[pid] = postcode

    print(f"  Loaded {len(postcodes):,} postcodes")
    return postcodes


def load_address_mesh_blocks(extract_dir: str) -> Dict[str, str]:
    """
    Load mesh block assignments from ADDRESS_MESH_BLOCK_2021 PSV files.

    Returns:
        Dict mapping ADDRESS_DETAIL_PID to MB_2021_PID
    """
    print("Loading mesh block assignments from ADDRESS_MESH_BLOCK_2021 files...")
    mb_files = find_psv_files(extract_dir, "ADDRESS_MESH_BLOCK_2021")

    address_to_mb: Dict[str, str] = {}
    for psv_file in mb_files:
        with open(psv_file, 'r', encoding='utf-8') as f:
            reader = csv.reader(f, delimiter='|')
            header = next(reader, None)
            if header:
                header_upper = [h.upper().strip() for h in header]
                try:
                    pid_idx = header_upper.index('ADDRESS_DETAIL_PID')
                    mb_pid_idx = header_upper.index('MB_2021_PID')
                except ValueError:
                    pid_idx = 3
                    mb_pid_idx = 5

                for row in reader:
                    if len(row) > max(pid_idx, mb_pid_idx):
                        pid = row[pid_idx].strip()
                        mb_pid = row[mb_pid_idx].strip()
                        if pid and mb_pid:
                            address_to_mb[pid] = mb_pid

    print(f"  Loaded {len(address_to_mb):,} address to mesh block mappings")
    return address_to_mb


def load_mesh_block_codes(extract_dir: str) -> Dict[str, str]:
    """
    Load mesh block codes from MB_2021 PSV files.

    Returns:
        Dict mapping MB_2021_PID to MB_2021_CODE
    """
    print("Loading mesh block codes from MB_2021 files...")
    mb_files = find_psv_files(extract_dir, "MB_2021")

    # Filter out ADDRESS_MESH_BLOCK files
    mb_files = [f for f in mb_files if "ADDRESS_MESH_BLOCK" not in f]

    mb_codes: Dict[str, str] = {}
    for psv_file in mb_files:
        with open(psv_file, 'r', encoding='utf-8') as f:
            reader = csv.reader(f, delimiter='|')
            header = next(reader, None)
            if header:
                header_upper = [h.upper().strip() for h in header]
                try:
                    pid_idx = header_upper.index('MB_2021_PID')
                    code_idx = header_upper.index('MB_2021_CODE')
                except ValueError:
                    pid_idx = 0
                    code_idx = 3

                for row in reader:
                    if len(row) > max(pid_idx, code_idx):
                        mb_pid = row[pid_idx].strip()
                        mb_code = row[code_idx].strip()
                        if mb_pid and mb_code:
                            mb_codes[mb_pid] = mb_code

    print(f"  Loaded {len(mb_codes):,} mesh block codes")
    return mb_codes


def process_gnaf_data(extract_dir: str, output_path: str, cache_dir: str) -> int:
    """
    Process G-NAF data to create Industry dataset with postcodes and SA3 information.

    Output columns:
    - GNAF: The unique address identifier (ADDRESS_DETAIL_PID)
    - LATITUDE: Geographic latitude coordinate
    - LONGITUDE: Geographic longitude coordinate
    - POSTCODE: Australian postcode
    - MB_2021_CODE: 2021 Census Mesh Block code
    - SA3_CODE: Statistical Area Level 3 code
    - SA3_NAME: Statistical Area Level 3 name
    - S2: S2 cell ID at level 19
    - S2_9: S2 cell ID at level 9
    """
    # Check if minimal mode (skip heavy lookups)
    minimal = os.environ.get('MINIMAL_MODE', '').lower() == '1'

    if minimal:
        print("Running in MINIMAL mode - skipping postcode/MB/SA3 lookups")
        postcodes = {}
        address_to_mb = {}
        mb_codes = {}
        mb_to_sa3 = {}
    else:
        # Load all lookup data first
        postcodes = load_postcodes(extract_dir)
        address_to_mb = load_address_mesh_blocks(extract_dir)
        mb_codes = load_mesh_block_codes(extract_dir)
        mb_to_sa3 = load_abs_mb_correspondence(cache_dir)

    print("\nProcessing ADDRESS_DEFAULT_GEOCODE files...")
    geocode_files = find_psv_files(extract_dir, "ADDRESS_DEFAULT_GEOCODE")

    if not geocode_files:
        print("ERROR: No ADDRESS_DEFAULT_GEOCODE files found!")
        print(f"Searched in: {extract_dir}")
        return 0

    print(f"Found {len(geocode_files)} geocode files")

    # Define schema
    schema = pa.schema([
        ('GNAF', pa.string()),
        ('LATITUDE', pa.float64()),
        ('LONGITUDE', pa.float64()),
        ('POSTCODE', pa.string()),
        ('MB_2021_CODE', pa.string()),
        ('SA3_CODE', pa.string()),
        ('SA3_NAME', pa.string()),
        ('S2', pa.uint64()),
        ('S2_9', pa.uint64()),
    ])

    # Process in chunks and write incrementally
    CHUNK_SIZE = 500000
    total_records = 0
    all_s2_9 = set()

    # Open ParquetWriter
    writer = pq.ParquetWriter(output_path, schema, compression='snappy', version='2.6')

    # Batch buffers
    gnaf_list = []
    lat_list = []
    lon_list = []
    postcode_list = []
    mb_code_list = []
    sa3_code_list = []
    sa3_name_list = []
    s2_list = []
    s2_9_list = []

    def flush_batch():
        nonlocal gnaf_list, lat_list, lon_list, postcode_list, mb_code_list
        nonlocal sa3_code_list, sa3_name_list, s2_list, s2_9_list, all_s2_9
        if not gnaf_list:
            return
        all_s2_9.update(s2_9_list)
        batch = pa.record_batch([
            pa.array(gnaf_list, type=pa.string()),
            pa.array(lat_list, type=pa.float64()),
            pa.array(lon_list, type=pa.float64()),
            pa.array(postcode_list, type=pa.string()),
            pa.array(mb_code_list, type=pa.string()),
            pa.array(sa3_code_list, type=pa.string()),
            pa.array(sa3_name_list, type=pa.string()),
            pa.array(s2_list, type=pa.uint64()),
            pa.array(s2_9_list, type=pa.uint64()),
        ], schema=schema)
        writer.write_batch(batch)
        gnaf_list = []
        lat_list = []
        lon_list = []
        postcode_list = []
        mb_code_list = []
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
                    pid_idx = 3
                    lat_idx = 6
                    lon_idx = 5

            for row in reader:
                if len(row) > max(pid_idx, lat_idx, lon_idx):
                    gnaf = row[pid_idx].strip()
                    lat_str = row[lat_idx].strip()
                    lon_str = row[lon_idx].strip()

                    if gnaf and lat_str and lon_str:
                        try:
                            lat = float(lat_str)
                            lon = float(lon_str)

                            # Get postcode
                            postcode = postcodes.get(gnaf, '')

                            # Get mesh block code and SA3
                            mb_pid = address_to_mb.get(gnaf, '')
                            mb_code = mb_codes.get(mb_pid, '') if mb_pid else ''
                            sa3_code, sa3_name = mb_to_sa3.get(mb_code, ('', ''))

                            # Compute S2 cell IDs
                            s2_19, s2_9 = compute_s2_cells(lat, lon)

                            gnaf_list.append(gnaf)
                            lat_list.append(lat)
                            lon_list.append(lon)
                            postcode_list.append(postcode)
                            mb_code_list.append(mb_code)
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

    # Flush remaining records
    flush_batch()
    writer.close()

    print(f"\nWrote {total_records:,} records to Industry.parquet")

    # Create Industry_S2_9.parquet with unique S2_9 values
    s2_9_output_path = output_path.replace('Industry.parquet', 'Industry_S2_9.parquet')
    print(f"\nWriting {len(all_s2_9):,} unique S2_9 values to Industry_S2_9.parquet...")
    unique_s2_9 = sorted(all_s2_9)
    s2_9_table = pa.table({
        'S2_9': pa.array(unique_s2_9, type=pa.uint64()),
    })

    pq.write_table(
        s2_9_table,
        s2_9_output_path,
        compression='snappy',
        version='2.6',
    )
    print(f"  Written {len(unique_s2_9):,} unique S2_9 values")

    return total_records


def create_industry_dataset(use_gda94: bool = False,
                           cache_dir: Optional[str] = None,
                           keep_download: bool = False) -> str:
    """
    Main function to create the Industry dataset.

    Args:
        use_gda94: Use GDA94 datum instead of GDA2020
        cache_dir: Directory to store/reuse downloaded files
        keep_download: Keep downloaded zip file after processing

    Returns:
        Path to the created Industry.csv file
    """
    url = GNAF_URL_GDA94 if use_gda94 else GNAF_URL
    output_path = os.path.join(os.getcwd(), OUTPUT_FILE)

    # Use cache_dir if provided, otherwise use temp directory
    if cache_dir:
        work_dir = cache_dir
        os.makedirs(work_dir, exist_ok=True)
        cleanup_work_dir = False
    else:
        work_dir = tempfile.mkdtemp(prefix="gnaf_")
        cleanup_work_dir = True

    zip_path = os.path.join(work_dir, "gnaf.zip")
    extract_dir = os.path.join(work_dir, "gnaf_extracted")

    try:
        # Check if already downloaded
        if os.path.exists(zip_path):
            print(f"Using cached download: {zip_path}")
        else:
            download_with_progress(url, zip_path, "G-NAF dataset (file is ~1.7GB, may take several minutes)")

        # Extract if not already extracted
        if not os.path.exists(extract_dir) or not os.listdir(extract_dir):
            os.makedirs(extract_dir, exist_ok=True)
            extract_gnaf_data(zip_path, extract_dir)
        else:
            print(f"Using cached extraction: {extract_dir}")

        # Process and create Industry dataset
        total_records = process_gnaf_data(extract_dir, output_path, work_dir)

        if total_records > 0:
            # Get file size
            file_size_mb = os.path.getsize(output_path) / (1024 * 1024)

            print(f"\n{'='*60}")
            print(f"SUCCESS: Created {OUTPUT_FILE}")
            print(f"Total records: {total_records:,}")
            print(f"File size: {file_size_mb:.1f} MB")
            print(f"Location: {output_path}")
            print(f"{'='*60}")

            # Show sample
            print("\nSample data (first 5 rows):")
            sample_table = pq.read_table(output_path).slice(0, 5)
            for i in range(sample_table.num_rows):
                row = {col: sample_table.column(col)[i].as_py() for col in sample_table.column_names}
                print(row)

            print("\nSchema:")
            print(pq.read_schema(output_path))
        else:
            print("ERROR: No records were processed!")

    finally:
        # Cleanup
        if cleanup_work_dir and not keep_download:
            print(f"\nCleaning up temporary files...")
            shutil.rmtree(work_dir, ignore_errors=True)
        elif not keep_download and os.path.exists(zip_path):
            os.remove(zip_path)

    return output_path


def main():
    """Main entry point."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Create Industry dataset from Australian G-NAF data",
        epilog="""
Data Source: Geoscape G-NAF via data.gov.au
License: CC BY 4.0 with EULA restrictions
Attribution: G-NAF © Geoscape Australia licensed by the Commonwealth of Australia
        """
    )
    parser.add_argument(
        '--gda94',
        action='store_true',
        help='Use GDA94 datum instead of GDA2020 (default)'
    )
    parser.add_argument(
        '--cache-dir',
        type=str,
        help='Directory to cache downloaded files for reuse'
    )
    parser.add_argument(
        '--keep-download',
        action='store_true',
        help='Keep downloaded zip file after processing'
    )

    args = parser.parse_args()

    print("="*60)
    print("Australian G-NAF Industry Dataset Creator")
    print("="*60)
    print()
    print("This script will download and process the G-NAF dataset")
    print("and ABS correspondence data to create Industry.parquet with columns:")
    print("  - GNAF: Unique address identifier")
    print("  - LATITUDE: Geographic latitude")
    print("  - LONGITUDE: Geographic longitude")
    print("  - POSTCODE: Australian postcode")
    print("  - MB_2021_CODE: 2021 Census Mesh Block code")
    print("  - SA3_CODE: Statistical Area Level 3 code")
    print("  - SA3_NAME: Statistical Area Level 3 name")
    print("  - S2: S2 cell ID at level 19")
    print("  - S2_9: S2 cell ID at level 9")
    print()
    print("Also creates Industry_S2_9.parquet with unique S2_9 values.")
    print()
    print(f"Datum: {'GDA94' if args.gda94 else 'GDA2020'}")
    print()

    create_industry_dataset(
        use_gda94=args.gda94,
        cache_dir=args.cache_dir,
        keep_download=args.keep_download
    )


if __name__ == "__main__":
    main()
