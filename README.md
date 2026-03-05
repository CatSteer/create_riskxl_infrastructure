# create_riskxl_infrastructure

Infrastructure for creating RiskXL datasets from Australian government data sources.

## Industry Dataset

The Industry dataset contains geocoded address identifiers from the Australian Government PSMA G-NAF (Geocoded National Address File).

### Columns

| Column | Description |
|--------|-------------|
| GNAF | Unique address identifier (ADDRESS_DETAIL_PID) |
| LATITUDE | Geographic latitude coordinate |
| LONGITUDE | Geographic longitude coordinate |

### Data Source

- **Dataset**: Geoscape G-NAF (February 2026 release)
- **Source**: [data.gov.au](https://data.gov.au/data/dataset/geocoded-national-address-file-g-naf)
- **License**: [CC BY 4.0 with EULA](https://data.gov.au/data/dataset/geocoded-national-address-file-g-naf/resource/09f74802-08b1-4214-a6ea-3591b2753d30)
- **Records**: ~15.8 million addresses

### Usage

```bash
# Install dependencies
pip install -r requirements.txt

# Create Industry.parquet (uses GDA2020 datum by default)
python create_industry_dataset.py

# Use GDA94 datum instead
python create_industry_dataset.py --gda94

# Cache downloaded files for reuse
python create_industry_dataset.py --cache-dir ./gnaf_cache

# Keep the downloaded zip file
python create_industry_dataset.py --keep-download
```

### Output Format

The output is a Parquet file with Snappy compression:

| Column | Type | Description |
|--------|------|-------------|
| GNAF | string | Unique address identifier |
| LATITUDE | float64 | Geographic latitude |
| LONGITUDE | float64 | Geographic longitude |

### Requirements

- Python 3.8+
- pyarrow >= 14.0.0
- Approximately 2GB disk space for download
- Approximately 5GB disk space for extraction (temporary)

### Attribution

> G-NAF © [Geoscape Australia](https://geoscape.com.au/legal/data-copyright-and-disclaimer/) licensed by the Commonwealth of Australia under the [Open Geo-coded National Address File (G-NAF) End User Licence Agreement](https://data.gov.au/data/dataset/geocoded-national-address-file-g-naf/resource/09f74802-08b1-4214-a6ea-3591b2753d30).
