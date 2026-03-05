#!/usr/bin/env python3
"""
Create NSW-only 10% sample from Industry_full.parquet.
Produces Industry.parquet and Industry_S2_9.parquet.
"""

import pyarrow as pa
import pyarrow.parquet as pq
import pyarrow.compute as pc
import numpy as np

def main():
    print("Loading Industry_full.parquet...")
    table = pq.read_table('Industry_full.parquet')
    print(f"Total rows: {table.num_rows:,}")

    # Filter for NSW (SA3_CODE starts with '1' for NSW)
    # NSW SA3 codes are 10101-12703
    sa3_codes = table.column('SA3_CODE').to_pylist()
    nsw_mask = [str(code).startswith('1') for code in sa3_codes]

    nsw_indices = [i for i, is_nsw in enumerate(nsw_mask) if is_nsw]
    print(f"NSW rows: {len(nsw_indices):,}")

    # Sample 10%
    np.random.seed(42)
    sample_size = int(len(nsw_indices) * 0.10)
    sampled_indices = np.random.choice(nsw_indices, size=sample_size, replace=False)
    sampled_indices.sort()
    print(f"Sampled 10%: {len(sampled_indices):,} rows")

    # Create new GNAF_NUM (0-indexed for sampled data)
    sampled_table = table.take(sampled_indices)

    # Renumber GNAF_NUM
    new_gnaf_num = pa.array(range(len(sampled_indices)), type=pa.uint32())

    # Create Industry.parquet with only GNAF_NUM and S2
    industry_table = pa.table({
        'GNAF_NUM': new_gnaf_num,
        'S2': sampled_table.column('S2')
    })

    pq.write_table(industry_table, 'Industry.parquet', compression='snappy')
    print(f"Written Industry.parquet: {len(sampled_indices):,} rows")

    # Create Industry_S2_9.parquet with unique S2_9 values
    s2_9_values = sampled_table.column('S2_9').to_pylist()
    unique_s2_9 = sorted(set(s2_9_values))

    s2_9_table = pa.table({
        'S2_9': pa.array(unique_s2_9, type=pa.uint64())
    })

    pq.write_table(s2_9_table, 'Industry_S2_9.parquet', compression='snappy')
    print(f"Written Industry_S2_9.parquet: {len(unique_s2_9):,} unique S2_9 cells")

    # Also update Industry_full.parquet to NSW-only 10% sample
    full_columns = ['GNAF_NUM', 'GNAF', 'LATITUDE', 'LONGITUDE', 'POSTCODE',
                    'SA3_CODE', 'SA3_NAME', 'S2', 'S2_9']

    full_data = {col: sampled_table.column(col) for col in full_columns if col != 'GNAF_NUM'}
    full_data['GNAF_NUM'] = new_gnaf_num

    # Reorder columns
    industry_full_table = pa.table({col: full_data[col] for col in full_columns})

    pq.write_table(industry_full_table, 'Industry_full.parquet', compression='snappy')
    print(f"Updated Industry_full.parquet: {len(sampled_indices):,} rows (NSW 10% sample)")

    print("\nDone!")

if __name__ == '__main__':
    main()
