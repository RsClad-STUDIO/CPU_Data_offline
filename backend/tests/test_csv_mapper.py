import unittest
from unittest.mock import patch

from cpu_data.infrastructure.importers.csv_mapper import (
    CSVMappingError,
    preview_csv,
)


class CSVMapperTests(unittest.TestCase):
    def test_maps_common_english_and_japanese_headers(self):
        preview = preview_csv(
            "CPU Name,メーカー,コア数,Threads,PassMark CPU Mark\n"
            "Intel Core i7-13700K,Intel,16,24,45646\n".encode()
        )
        row = preview.rows[0]
        self.assertEqual(row.status, "new")
        self.assertEqual(row.record.name, "Intel Core i7-13700K")
        self.assertEqual(row.record.brand, "Intel")
        self.assertEqual(row.record.cores, "16")
        self.assertEqual(row.record.threads, "24")
        self.assertEqual(row.record.passmark_score, 45646)


    def test_maps_all_passmark_mega_list_columns(self):
        preview = preview_csv(
            b"CPU Name,Number of Sockets,Cores,Price,CPU Mark,CPU Value,Thread Mark,Thread Value,TDP (W),Power Perf.,Test Date,Socket,Category\n"
            b'CPU A,Single,8,"$100","9,999",12.5,737,0.92,65,150,Nov 2026,LGA1700,Desktop\n'
        )
        self.assertEqual(preview.rows[0].status, "new")
        record = preview.rows[0].record
        self.assertEqual(record.name, "CPU A")
        self.assertEqual(record.number_of_sockets, "Single")
        self.assertEqual(record.cores, "8")
        self.assertEqual(record.price, "$100")
        self.assertEqual(record.passmark_score, 9999)
        self.assertEqual(record.cpu_value, "12.5")
        self.assertEqual(record.thread_mark, 737)
        self.assertEqual(record.thread_value, "0.92")
        self.assertEqual(record.tdp, "65")
        self.assertEqual(record.power_perf, "150")
        self.assertEqual(record.test_date, "Nov 2026")
        self.assertEqual(record.socket, "LGA1700")
        self.assertEqual(record.category, "Desktop")
        self.assertEqual(preview.unknown_columns, ())

    def test_maps_canonical_snake_case_headers(self):
        preview = preview_csv(
            b"name,brand,processor_type,family,cores,threads,base_clock,boost_clock,"
            b"tdp,socket,process,memory_support,igpu,category,source_url,source_record_id\n"
            b"AMD Ryzen 7 7700X,AMD,cpu,Raphael,8,16,4.5 GHz,Up to 5.4 GHz,"
            b"105W,AM5,TSMC 5nm,DDR5,AMD Radeon Graphics,Desktops,"
            b"https://www.amd.com/example,100-000000591\n"
        )
        row = preview.rows[0]
        self.assertEqual(row.status, "new")
        self.assertEqual(row.record.processor_type, "cpu")
        self.assertEqual(row.record.base_clock, "4.5 GHz")
        self.assertEqual(row.record.boost_clock, "Up to 5.4 GHz")
        self.assertEqual(row.record.memory_support, "DDR5")
        self.assertEqual(row.record.source_url, "https://www.amd.com/example")
        self.assertEqual(row.unknown_fields, {"source_record_id": "100-000000591"})
        self.assertEqual(preview.unknown_columns, ("source_record_id",))

    def test_maps_processor_type_headers_and_normalizes_case(self):
        preview = preview_csv(b"CPU Name,Product Type\nExample SoC,SOC\n")
        self.assertEqual(preview.rows[0].status, "new")
        self.assertEqual(preview.rows[0].record.processor_type, "soc")

    def test_rejects_invalid_processor_type(self):
        preview = preview_csv(b"CPU Name,Processor Type\nExample CPU,system\n")
        self.assertEqual(preview.rows[0].status, "error")

    def test_rejects_clear_marker_for_processor_type(self):
        preview = preview_csv(b"CPU Name,Processor Type\nExample CPU,__CLEAR__\n")
        self.assertEqual(preview.rows[0].status, "error")

    def test_missing_processor_type_defaults_to_unknown_for_new_rows(self):
        preview = preview_csv(b"CPU Name\nNew CPU\n")
        self.assertEqual(preview.rows[0].record.processor_type, "unknown")

    def test_missing_processor_type_preserves_existing_type_on_update(self):
        preview = preview_csv(
            b"CPU Name\nExisting SoC\n",
            existing_records=[{"name": "Existing SoC", "processor_type": "soc"}],
        )
        self.assertEqual(preview.rows[0].status, "update")
        self.assertEqual(preview.rows[0].record.processor_type, "soc")

    def test_generic_score_is_not_assigned_to_passmark(self):
        preview = preview_csv(b"CPU Name,Score\nIntel Core i7-13700K,45646\n")
        self.assertIsNone(preview.rows[0].record.passmark_score)
        self.assertEqual(preview.unknown_columns, ("Score",))
        self.assertEqual(preview.rows[0].unknown_fields["Score"], "45646")

    def test_explicit_mapping_can_assign_a_generic_score(self):
        preview = preview_csv(
            b"Processor,Score\nIntel Core i7-13700K,45646\n",
            column_mapping={"Processor": "name", "Score": "passmark_score"},
        )
        self.assertEqual(preview.rows[0].record.passmark_score, 45646)

    def test_rejects_non_integer_passmark_score(self):
        preview = preview_csv(b'CPU Name,PassMark Score\nIntel Core i7-13700K,"45.6k"\n')
        self.assertEqual(preview.rows[0].status, "error")
        self.assertIn("whole number", preview.rows[0].errors[0])

    def test_accepts_comma_grouped_passmark_score(self):
        preview = preview_csv(
            b'CPU Name,PassMark Score\nIntel Core i7-13700K,"15,967"\n'
        )
        self.assertEqual(preview.rows[0].status, "new")
        self.assertEqual(preview.rows[0].record.passmark_score, 15967)

    def test_rejects_malformed_comma_grouped_passmark_score(self):
        for score in ("15,96", "1,23,456", "1234,567"):
            with self.subTest(score=score):
                preview = preview_csv(
                    f'CPU Name,PassMark Score\nIntel Core i7-13700K,"{score}"\n'.encode()
                )
                self.assertEqual(preview.rows[0].status, "error")

    def test_rejects_negative_passmark_score(self):
        preview = preview_csv(b"CPU Name,PassMark Score\nIntel Core i7-13700K,-1\n")
        self.assertEqual(preview.rows[0].status, "error")

    def test_accepts_maximum_signed_sqlite_integer_passmark_score(self):
        maximum = 9_223_372_036_854_775_807
        preview = preview_csv(f"CPU Name,PassMark Score\nCPU A,{maximum}\n".encode())
        self.assertEqual(preview.rows[0].status, "new")
        self.assertEqual(preview.rows[0].record.passmark_score, maximum)

    def test_rejects_passmark_score_above_sqlite_integer_maximum(self):
        overflow = 9_223_372_036_854_775_808
        preview = preview_csv(f"CPU Name,PassMark Score\nCPU A,{overflow}\n".encode())
        self.assertEqual(preview.rows[0].status, "error")
        self.assertIn("SQLite INTEGER maximum", preview.rows[0].errors[0])

    def test_escaped_clear_marker_is_preserved_as_literal_value(self):
        preview = preview_csv(
            b"CPU Name,Brand\nCPU A,\\__CLEAR__\n",
            existing_records=[{"name": "CPU A"}],
        )
        row = preview.rows[0]
        self.assertEqual(row.status, "update")
        self.assertEqual(row.record.brand, "__CLEAR__")
        self.assertEqual(row.clear_fields, ())

    def test_classifies_exact_existing_cpu_as_update(self):
        preview = preview_csv(
            b"CPU Name,Brand\nIntel Core i7-13700K,Intel\n",
            existing_records=[{"name": "  intel   core i7-13700k "}],
        )
        self.assertEqual(preview.rows[0].status, "update")

    def test_passmark_source_alias_uses_csv_cpu_mark(self):
        preview = preview_csv(
            b"CPU Name,PassMark Score,Brand" + bytes([10])
            + b"Alias CPU,999,AMD" + bytes([10]),
            existing_records=[{
                "name": "Canonical CPU",
                "passmark_score": 12345,
                "processor_type": "cpu",
            }],
            existing_aliases=[{
                "source_name": "Alias CPU",
                "canonical_record": {
                    "name": "Canonical CPU",
                    "passmark_score": 12345,
                    "processor_type": "cpu",
                },
            }],
            source_name="passmark",
        )
        row = preview.rows[0]
        self.assertEqual(row.status, "update")
        self.assertEqual(row.matched_by, "source_alias")
        self.assertEqual(row.record.name, "Canonical CPU")
        self.assertEqual(row.record.passmark_score, 999)
        self.assertEqual(row.record.brand, "AMD")

    def test_non_passmark_source_alias_preserves_canonical_passmark_score(self):
        preview = preview_csv(
            b"CPU Name,PassMark Score,Brand\nAlias CPU,999,AMD\n",
            existing_records=[{
                "name": "Canonical CPU",
                "passmark_score": 12345,
                "processor_type": "cpu",
            }],
            existing_aliases=[{
                "source_name": "Alias CPU",
                "canonical_record": {
                    "name": "Canonical CPU",
                    "passmark_score": 12345,
                    "processor_type": "cpu",
                },
            }],
            source_name="vendor-a",
        )
        row = preview.rows[0]
        self.assertEqual(row.status, "update")
        self.assertEqual(row.record.passmark_score, 12345)

    def test_classifies_unmatched_cpu_as_new(self):
        preview = preview_csv(
            b"CPU Name\nIntel Core i7-13700K\n",
            existing_records=[{"name": "Intel Core i5-12400"}],
        )
        self.assertEqual(preview.rows[0].status, "new")

    def test_duplicate_existing_identity_is_ambiguous(self):
        preview = preview_csv(
            b"CPU Name\nIntel Core i7-13700K\n",
            existing_records=[
                {"name": "Intel Core i7-13700K"},
                {"name": "intel core i7-13700k"},
            ],
        )
        self.assertEqual(preview.rows[0].status, "ambiguous")

    def test_duplicate_input_identity_is_ambiguous(self):
        preview = preview_csv(
            b"CPU Name\nIntel Core i7-13700K\nintel core i7-13700k\n"
        )
        self.assertEqual([row.status for row in preview.rows], ["ambiguous", "ambiguous"])

    def test_preserves_unknown_columns_for_each_row(self):
        preview = preview_csv(b"CPU Name,Unknown Metric\nIntel Core i7-13700K,abc\n")
        self.assertEqual(preview.unknown_columns, ("Unknown Metric",))
        self.assertEqual(preview.rows[0].unknown_fields, {"Unknown Metric": "abc"})

    def test_requires_cpu_name_mapping(self):
        with self.assertRaises(CSVMappingError):
            preview_csv(b"Brand,Score\nIntel,123\n")

    def test_rejects_conflicting_field_mappings(self):
        with self.assertRaises(CSVMappingError):
            preview_csv(
                b"CPU Name,Processor\nIntel Core i7,Intel Core i7\n",
                column_mapping={"Processor": "name"},
            )

    def test_rejects_unknown_explicit_target(self):
        with self.assertRaises(CSVMappingError):
            preview_csv(
                b"Processor\nIntel Core i7\n",
                column_mapping={"Processor": "unknown_field"},
            )

    def test_blank_cells_are_not_marked_for_clearing(self):
        preview = preview_csv(
            b"CPU Name,Brand,PassMark Score\nIntel Core i7-13700K,,\n",
            existing_records=[{"name": "Intel Core i7-13700K"}],
        )
        row = preview.rows[0]
        self.assertEqual(row.status, "update")
        self.assertIsNone(row.record.brand)
        self.assertIsNone(row.record.passmark_score)
        self.assertEqual(row.clear_fields, ())

    def test_explicit_clear_marker_is_reported_for_only_selected_fields(self):
        preview = preview_csv(
            b"CPU Name,Brand,PassMark Score\n"
            b"Intel Core i7-13700K,__CLEAR__,__CLEAR__\n",
            existing_records=[{"name": "Intel Core i7-13700K"}],
        )
        row = preview.rows[0]
        self.assertEqual(row.status, "update")
        self.assertIsNone(row.record.brand)
        self.assertIsNone(row.record.passmark_score)
        self.assertEqual(row.clear_fields, ("brand", "passmark_score"))

    def test_cpu_name_cannot_be_explicitly_cleared(self):
        preview = preview_csv(b"CPU Name\n__CLEAR__\n")
        self.assertEqual(preview.rows[0].status, "error")
        self.assertIn("cannot be explicitly cleared", preview.rows[0].errors[0])
        self.assertEqual(preview.rows[0].clear_fields, ())

    def test_preview_counts_all_statuses(self):
        preview = preview_csv(
            b"CPU Name,PassMark Score\n"
            b"Intel Core i7-13700K,45646\n"
            b"AMD Ryzen 7 7800X3D,unknown\n",
            existing_records=[{"name": "Intel Core i7-13700K"}],
        )
        self.assertEqual(
            preview.counts,
            {"new": 0, "update": 1, "ambiguous": 0, "error": 1},
        )

    def test_carries_source_provenance_without_changing_csv_data(self):
        raw = b"CPU Name\nIntel Core i7-13700K\n"
        preview = preview_csv(
            raw,
            source_name="vendor-catalog",
            retrieved_at="2026-11-24",
            profile="catalog-v1",
        )
        import hashlib
        self.assertEqual(preview.sha256, hashlib.sha256(raw).hexdigest())
        self.assertEqual(preview.source_name, "vendor-catalog")
        self.assertEqual(preview.retrieved_at, "2026-11-24")
        self.assertEqual(preview.profile, "catalog-v1")

    def test_rejects_csv_bytes_above_size_limit(self):
        from cpu_data.infrastructure.importers import csv_reader
        with (
            patch.object(csv_reader, "MAX_CSV_BYTES", 8),
            self.assertRaisesRegex(ValueError, "size limit"),
        ):
            preview_csv(b"CPU Name\nCPU A\n")

    def test_accepts_csv_bytes_at_size_limit(self):
        from cpu_data.infrastructure.importers import csv_reader
        raw = b"A\n12345\n"  # Exactly 8 bytes.
        self.assertEqual(len(raw), 8)
        with patch.object(csv_reader, "MAX_CSV_BYTES", 8):
            document = csv_reader.read_csv(raw)
        self.assertEqual(len(document.rows), 1)

    def test_rejects_csv_with_too_many_columns(self):
        from cpu_data.infrastructure.importers import csv_reader
        with (
            patch.object(csv_reader, "MAX_CSV_COLUMNS", 2),
            self.assertRaisesRegex(ValueError, "column limit"),
        ):
            preview_csv(b"CPU Name,Brand,Family\nCPU A,Vendor,Family A\n")

    def test_accepts_csv_at_column_limit(self):
        from cpu_data.infrastructure.importers import csv_reader
        with patch.object(csv_reader, "MAX_CSV_COLUMNS", 2):
            document = csv_reader.read_csv(b"CPU Name,Brand\nCPU A,Vendor\n")
        self.assertEqual(len(document.headers), 2)

    def test_rejects_csv_with_too_many_data_rows(self):
        from cpu_data.infrastructure.importers import csv_reader
        with (
            patch.object(csv_reader, "MAX_CSV_ROWS", 1),
            self.assertRaisesRegex(ValueError, "row limit"),
        ):
            preview_csv(b"CPU Name\nCPU A\nCPU B\n")

    def test_accepts_csv_at_data_row_limit(self):
        from cpu_data.infrastructure.importers import csv_reader

        with patch.object(csv_reader, "MAX_CSV_ROWS", 2):
            document = csv_reader.read_csv(b"CPU Name\nCPU A\nCPU B\n")
        self.assertEqual(len(document.rows), 2)

    def test_preview_does_not_import_or_write_to_database(self):
        import inspect

        from cpu_data.infrastructure.importers import csv_mapper
        source = inspect.getsource(csv_mapper)
        self.assertNotIn("sqlite3", source)
        self.assertNotIn("upsert_many", source)
        self.assertNotIn("init_db", source)


if __name__ == "__main__":
    unittest.main()
