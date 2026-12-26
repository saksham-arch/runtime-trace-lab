import unittest
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from runtime_trace_lab.__main__ import load_spans, main

from runtime_trace_lab import (
    Span,
    analyze_spans,
    summarize_operations,
    summarize_trace,
)


class SpanAnalysisTests(unittest.TestCase):
    def test_cli_limits_ranked_operations_without_changing_shares(self) -> None:
        source = StringIO(
            '{"span_id":"root","name":"root","start_ns":0,"end_ns":10}\n'
            '{"span_id":"child","parent_id":"root","name":"child","start_ns":0,"end_ns":6}\n'
        )
        output = StringIO()
        with patch(
            "sys.argv", ["runtime-trace-lab", "-", "--summary", "--top-operations", "1"]
        ), patch("sys.stdin", source), redirect_stdout(output):
            main()
        payload = json.loads(output.getvalue())
        self.assertEqual(len(payload["operations"]), 1)
        self.assertEqual(payload["operations"][0]["name"], "child")
        self.assertEqual(payload["operations"][0]["exclusive_share_of_total"], 0.6)
        self.assertEqual(len(payload["spans"]), 2)

    def test_cli_reads_jsonl_from_standard_input(self) -> None:
        source = StringIO(
            '{"span_id":"root","name":"work","start_ns":0,"end_ns":10}\n'
        )
        output = StringIO()
        with patch("sys.argv", ["runtime-trace-lab", "-", "--summary"]), patch(
            "sys.stdin", source
        ), redirect_stdout(output):
            main()

        payload = json.loads(output.getvalue())
        self.assertEqual(payload["trace"]["span_count"], 1)
        self.assertEqual(payload["spans"][0]["inclusive_ns"], 10)

    def test_stdin_errors_report_stream_line_number(self) -> None:
        with patch("sys.argv", ["runtime-trace-lab", "-"]), patch(
            "sys.stdin", StringIO("\n{}\n")
        ), self.assertRaisesRegex(ValueError, "invalid span on line 2"):
            main()

    def test_direct_span_construction_rejects_coerced_fields(self) -> None:
        invalid = [
            (1, None, "work", 0, 1),
            ("a", 1, "work", 0, 1),
            ("a", None, 1, 0, 1),
            ("a", None, "work", True, 1),
            ("a", None, "work", 0, "1"),
        ]
        for fields in invalid:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                Span(*fields)

    def test_jsonl_loader_rejects_duplicate_fields(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "trace.jsonl"
            path.write_text(
                '{"span_id":"a","span_id":"b","name":"work","start_ns":0,"end_ns":1}\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "duplicate field 'span_id'"):
                load_spans(path)

    def test_jsonl_loader_rejects_coerced_identifiers_and_timestamps(self) -> None:
        invalid_lines = [
            '{"span_id":1,"name":"work","start_ns":0,"end_ns":1}',
            '{"span_id":"a","parent_id":1,"name":"work","start_ns":0,"end_ns":1}',
            '{"span_id":"a","name":"work","start_ns":0.5,"end_ns":1}',
            '{"span_id":"a","name":"work","start_ns":true,"end_ns":1}',
            '["a", "work", 0, 1]',
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "trace.jsonl"
            for line in invalid_lines:
                with self.subTest(line=line):
                    path.write_text(line + "\n", encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "invalid span on line 1"):
                        load_spans(path)

    def test_calculates_exclusive_time_without_double_counting_overlap(self) -> None:
        spans = [
            Span("root", None, "request", 0, 100),
            Span("a", "root", "database", 10, 50),
            Span("b", "root", "cache", 40, 70),
        ]
        timings = {item.span_id: item for item in analyze_spans(spans)}
        self.assertEqual(timings["root"].inclusive_ns, 100)
        self.assertEqual(timings["root"].exclusive_ns, 40)
        self.assertEqual(timings["root"].depth, 0)
        self.assertEqual(timings["a"].depth, 1)
        self.assertEqual(timings["a"].exclusive_ns, 40)

    def test_rejects_duplicate_or_missing_parent(self) -> None:
        with self.assertRaises(ValueError):
            analyze_spans([Span("a", None, "one", 0, 1), Span("a", None, "two", 0, 1)])
        with self.assertRaises(ValueError):
            analyze_spans([Span("child", "missing", "work", 0, 1)])

    def test_rejects_child_outside_parent(self) -> None:
        with self.assertRaises(ValueError):
            analyze_spans([Span("root", None, "root", 5, 10), Span("child", "root", "child", 4, 9)])

    def test_rejects_parent_cycle(self) -> None:
        with self.assertRaises(ValueError):
            analyze_spans([Span("a", "b", "one", 0, 1), Span("b", "a", "two", 0, 1)])

    def test_summarizes_overlapping_root_coverage(self) -> None:
        summary = summarize_trace(
            [Span("a", None, "worker-a", 10, 50), Span("b", None, "worker-b", 40, 80)]
        )
        self.assertEqual(summary.span_count, 2)
        self.assertEqual(summary.root_count, 2)
        self.assertEqual(summary.wall_time_ns, 70)
        self.assertEqual(summary.root_covered_ns, 70)
        self.assertEqual(summary.root_gap_count, 0)
        self.assertEqual(summary.root_coverage_ratio, 1.0)
        self.assertEqual(summary.peak_concurrency, 2)
        self.assertEqual(summary.maximum_depth, 0)

    def test_reports_nested_span_depth_and_trace_maximum(self) -> None:
        spans = [
            Span("root", None, "request", 0, 100),
            Span("child", "root", "controller", 10, 90),
            Span("grandchild", "child", "database", 20, 50),
        ]
        timings = {item.span_id: item for item in analyze_spans(spans)}
        summary = summarize_trace(spans)

        self.assertEqual(timings["root"].depth, 0)
        self.assertEqual(timings["child"].depth, 1)
        self.assertEqual(timings["grandchild"].depth, 2)
        self.assertEqual(summary.maximum_depth, 2)

    def test_depths_work_when_children_precede_their_parents(self) -> None:
        spans = [
            Span("leaf", "child", "leaf", 20, 30),
            Span("child", "root", "child", 10, 40),
            Span("root", None, "root", 0, 50),
        ]
        depths = {timing.span_id: timing.depth for timing in analyze_spans(spans)}
        self.assertEqual(depths, {"root": 0, "child": 1, "leaf": 2})

    def test_reports_gaps_between_root_spans(self) -> None:
        summary = summarize_trace(
            [
                Span("a", None, "worker-a", 0, 20),
                Span("b", None, "worker-b", 40, 50),
            ]
        )

        self.assertEqual(summary.wall_time_ns, 50)
        self.assertEqual(summary.root_covered_ns, 30)
        self.assertEqual(summary.root_gap_count, 1)
        self.assertEqual(summary.largest_root_gap_ns, 20)
        self.assertEqual(summary.root_coverage_ratio, 0.6)

    def test_largest_root_gap_merges_overlapping_roots(self) -> None:
        summary = summarize_trace(
            [
                Span("a", None, "worker", 0, 20),
                Span("b", None, "worker", 10, 30),
                Span("c", None, "worker", 45, 50),
            ]
        )
        self.assertEqual(summary.largest_root_gap_ns, 15)
        self.assertEqual(summary.root_gap_count, 1)

    def test_counts_separate_root_coverage_gaps(self) -> None:
        summary = summarize_trace(
            [
                Span("a", None, "worker", 0, 10),
                Span("b", None, "worker", 20, 30),
                Span("c", None, "worker", 40, 50),
            ]
        )
        self.assertEqual(summary.root_gap_count, 2)
        self.assertEqual(summary.largest_root_gap_ns, 10)

    def test_zero_duration_root_does_not_split_a_coverage_gap(self) -> None:
        summary = summarize_trace(
            [
                Span("a", None, "worker", 0, 10),
                Span("marker", None, "event", 20, 20),
                Span("b", None, "worker", 30, 40),
            ]
        )
        self.assertEqual(summary.root_gap_count, 1)
        self.assertEqual(summary.largest_root_gap_ns, 20)

    def test_zero_duration_trace_has_undefined_root_coverage_ratio(self) -> None:
        summary = summarize_trace([Span("event", None, "marker", 5, 5)])
        self.assertEqual(summary.wall_time_ns, 0)
        self.assertEqual(summary.root_covered_ns, 0)
        self.assertIsNone(summary.root_coverage_ratio)

    def test_peak_concurrency_includes_nested_and_overlapping_spans(self) -> None:
        summary = summarize_trace(
            [
                Span("root", None, "request", 0, 100),
                Span("a", "root", "database", 10, 50),
                Span("b", "root", "cache", 40, 70),
            ]
        )
        self.assertEqual(summary.peak_concurrency, 3)

    def test_touching_and_zero_duration_spans_do_not_inflate_concurrency(self) -> None:
        summary = summarize_trace(
            [
                Span("a", None, "worker-a", 0, 10),
                Span("event", None, "marker", 5, 5),
                Span("b", None, "worker-b", 10, 20),
            ]
        )
        self.assertEqual(summary.peak_concurrency, 1)

    def test_rejects_empty_trace_summary(self) -> None:
        with self.assertRaises(ValueError):
            summarize_trace([])

    def test_summarizes_repeated_operations_by_exclusive_cost(self) -> None:
        spans = [
            Span("root", None, "request", 0, 100),
            Span("db-1", "root", "database", 10, 30),
            Span("db-2", "root", "database", 40, 70),
            Span("cache", "root", "cache", 80, 90),
        ]

        database, request, cache = summarize_operations(spans)

        self.assertEqual(database.name, "database")
        self.assertEqual(database.span_count, 2)
        self.assertEqual(database.total_inclusive_ns, 50)
        self.assertEqual(database.median_inclusive_ns, 25)
        self.assertEqual(database.p95_inclusive_ns, 30)
        self.assertEqual(database.total_exclusive_ns, 50)
        self.assertEqual(database.exclusive_share_of_total, 0.5)
        self.assertEqual(database.p95_exclusive_ns, 30)
        self.assertEqual(request.name, "request")
        self.assertEqual(request.total_exclusive_ns, 40)
        self.assertEqual(request.exclusive_share_of_total, 0.4)
        self.assertEqual(request.p95_inclusive_ns, 100)
        self.assertEqual(request.p95_exclusive_ns, 40)
        self.assertEqual(cache.total_exclusive_ns, 10)
        self.assertEqual(cache.exclusive_share_of_total, 0.1)

    def test_operation_p95_uses_nearest_rank(self) -> None:
        spans = [
            Span(str(index), None, "work", index * 100, index * 100 + index)
            for index in range(1, 21)
        ]

        summary = summarize_operations(spans)[0]

        self.assertEqual(summary.p95_inclusive_ns, 19)
        self.assertEqual(summary.p95_exclusive_ns, 19)

    def test_empty_operation_summary_is_empty(self) -> None:
        self.assertEqual(summarize_operations([]), [])

    def test_zero_duration_operations_have_no_exclusive_share(self) -> None:
        summary = summarize_operations(
            [Span("event", None, "marker", 5, 5)]
        )[0]

        self.assertIsNone(summary.exclusive_share_of_total)


if __name__ == "__main__":
    unittest.main()
