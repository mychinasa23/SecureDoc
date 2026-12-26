from services import pipeline
from services.pipeline import LevelResult
from services.report import format_report

def _report(verdict_levels=('visible', 'zero_width')):
    levels = [LevelResult(name, True) for name in verdict_levels]
    return pipeline.analyze('docx', levels, b'\x00' * 32, ['visible', 'zero_width'])

def test_report_escapes_user_text():
    report = _report()
    record = {'recipient': '<b>Иванов</b>', 'watermark_text': 'A & B', 'mode': 'strong', 'sha256_hash': 'x'}
    text = format_report(report, record, None, viewer_is_owner=True)
    assert '<b>Иванов</b>' not in text
    assert '&lt;b&gt;' in text and 'A &amp; B' in text

def test_report_hides_owner_details_from_strangers():
    report = _report()
    record = {'recipient': 'Иванов', 'watermark_text': 'Метка', 'mode': 'strong', 'sha256_hash': 'x'}
    assert 'Иванов' not in format_report(report, record, None, viewer_is_owner=False)
    assert 'Иванов' in format_report(report, record, None, viewer_is_owner=True)

def test_report_none_verdict():
    report = pipeline.analyze('docx', [LevelResult('visible', False)], b'\x00' * 32, ['visible'])
    assert report.verdict == 'none'
    assert 'не найдены' in format_report(report)
