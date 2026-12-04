"""Google JPEG metadata candidates are never treated as verified video."""
from pathlib import Path

from photo_search.media.live_photo import jpeg_motion_candidate

CAM = 'http://ns.google.com/photos/1.0/camera/'
CON = 'http://ns.google.com/photos/1.0/container/'
ITEM = 'http://ns.google.com/photos/1.0/container/item/'
RDF = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#'
HEADER = b'http://ns.adobe.com/xap/1.0/\x00'


def image(path: Path, xml: str, tail: bytes = b'VIDEO', padding: bytes = b'') -> Path:
    packet = HEADER + xml.encode()
    app = b'\xff\xe1' + (len(packet) + 2).to_bytes(2, 'big') + packet
    path.write_bytes(b'\xff\xd8' + app + b'\xff\xda\x00\x02' + b'pixels\xff\xd9' + padding + tail)
    return path


def v1(offset: str = '5') -> str:
    return f'<x xmlns:c="{CAM}" c:MicroVideo="1" c:MicroVideoVersion="1" c:MicroVideoOffset="{offset}"/>'


def v10(length: int = 5, padding: int = 0) -> str:
    return f'''<x xmlns:c="{CAM}" xmlns:co="{CON}" xmlns:i="{ITEM}" xmlns:r="{RDF}"
      c:MotionPhoto="1" c:MotionPhotoVersion="1" c:MicroVideoOffset="999">
      <co:Directory><r:Seq><r:li><co:Item i:Mime="image/jpeg" i:Semantic="Primary" i:Padding="{padding}"/></r:li>
      <r:li><co:Item i:Mime="video/mp4" i:Semantic="MotionPhoto" i:Length="{length}"/></r:li></r:Seq></co:Directory></x>'''


def test_separate_format_offset_rules(tmp_path: Path):
    for xml, name in ((v1(), 'google-v1'), (v10(), 'google-1.0')):
        path = image(tmp_path / 'test.jpg', xml)
        candidate = jpeg_motion_candidate(path)
        assert candidate is not None
        assert candidate.format == name
        assert path.read_bytes()[candidate.offset:candidate.offset + candidate.length] == b'VIDEO'


def test_padding_and_invalid_lengths(tmp_path: Path):
    path = image(tmp_path / 'test.jpg', v10(padding=3), padding=b'\0\0\0')
    assert jpeg_motion_candidate(path) is not None
    assert jpeg_motion_candidate(image(path, v10(padding=2), padding=b'\0\0\0')) is None
    assert jpeg_motion_candidate(image(path, v10(length=99999))) is None
    assert jpeg_motion_candidate(image(path, v1('99999'))) is None
    assert jpeg_motion_candidate(image(path, v1('0'))) is None


def test_bad_xml_and_entities_are_ignored(tmp_path: Path):
    path = tmp_path / 'test.jpg'
    assert jpeg_motion_candidate(image(path, '<broken>')) is None
    assert jpeg_motion_candidate(image(path, '<!DOCTYPE x [<!ENTITY a "1">]><x>&a;</x>')) is None
    assert jpeg_motion_candidate(image(path, v1().replace('c:MicroVideo="1"', 'c:MicroVideo="1" c:MicroVideo="1"'))) is None


def test_no_jpeg_or_motion_markers(tmp_path: Path):
    path = tmp_path / 'test.jpg'
    path.write_bytes(b'not a jpeg')
    assert jpeg_motion_candidate(path) is None
    assert jpeg_motion_candidate(image(path, '<x/>')) is None


def box(kind: bytes, data: bytes) -> bytes:
    return (len(data) + 8).to_bytes(4, 'big') + kind + data


def test_video_structure_is_bounded_and_requires_video_track(tmp_path: Path):
    from photo_search.media.live_photo import has_video_container

    video = box(b'ftyp', b'isom\x00\x00\x00\x00') + box(b'mdat', b'123') + box(
        b'moov', box(b'trak', box(b'mdia', box(b'hdlr', b'\x00' * 8 + b'vide')))
    )
    path = image(tmp_path / 'test.jpg', v10(len(video)), tail=video)
    candidate = jpeg_motion_candidate(path)
    assert candidate is not None and has_video_container(path, candidate)
    path.write_bytes(path.read_bytes().replace(b'vide', b'soun'))
    assert not has_video_container(path, candidate)
    path.write_bytes(path.read_bytes()[:-1])
    assert not has_video_container(path, candidate)


def test_apple_mov_identifier_requires_video_and_exact_tag(tmp_path: Path, monkeypatch):
    import json

    from photo_search.media import video
    from photo_search.media.live_photo import probe_apple_motion_identifier

    payload = {'format': {'format_name': 'mov,mp4', 'tags': {'com.apple.quicktime.content.identifier': 'ABC-123'}},
               'streams': [{'codec_type': 'video'}]}
    monkeypatch.setattr(video, '_run_bounded', lambda *args, **kwargs: json.dumps(payload).encode())
    args = dict(ffprobe=tmp_path / 'ffprobe', scratch_dir=tmp_path)
    assert probe_apple_motion_identifier(tmp_path / 'image.mov', **args) == 'ABC-123'
    payload['streams'] = [{'codec_type': 'audio'}]
    assert probe_apple_motion_identifier(tmp_path / 'image.mov', **args) is None
    payload['streams'] = [{'codec_type': 'video'}]
    payload['format']['tags'] = {'com.apple.quicktime.content.identifier': ''}
    assert probe_apple_motion_identifier(tmp_path / 'image.mov', **args) is None


def test_current_marker_takes_precedence_and_unset_timestamp(tmp_path: Path):
    path = tmp_path / 'test.jpg'
    xml = v1().replace('/>', ' c:MotionPhoto="0"/>')
    assert jpeg_motion_candidate(image(path, xml)) is None
    xml = v10().replace('c:MotionPhoto="1"', 'c:MotionPhotoPresentationTimestampUs="-1" c:MotionPhoto="1"')
    candidate = jpeg_motion_candidate(image(path, xml))
    assert candidate is not None and candidate.presentation_timestamp_us == -1


def test_segment_probe_limits_reads_to_advertised_extent(tmp_path: Path, monkeypatch):
    import json

    from photo_search.media import live_photo, video

    candidate = live_photo.MotionCandidate(100, 50, 'video/mp4', 'google-1.0', None)
    monkeypatch.setattr(live_photo, 'has_video_container', lambda *args: True)
    calls = []

    def run(arguments, **kwargs):
        calls.append(arguments)
        return json.dumps({'streams': [{'codec_type': 'video', 'codec_name': 'h264'}]}).encode()

    monkeypatch.setattr(video, '_run_bounded', run)
    assert live_photo.probe_motion_segment(tmp_path / 'file.jpg', candidate,
                                           ffprobe=tmp_path / 'ffprobe', scratch_dir=tmp_path)
    assert 'start,100,end,150' in calls[0][-1]
    assert calls[0][calls[0].index('-protocol_whitelist') + 1] == 'subfile,file'


def test_apple_maker_note_identifier_and_bounds():
    import struct

    from photo_search.media.live_photo import apple_maker_identifier

    value = b'identifier-123\0'
    header = b'Apple iOS\0\0\1MM'
    entry = struct.pack('>HHII', 17, 2, len(value), 32)
    note = header + struct.pack('>H', 1) + entry + bytes(4) + value
    assert apple_maker_identifier(note) == 'identifier-123'
    assert apple_maker_identifier(note[:-1]) is None
    assert apple_maker_identifier(note[:16] + struct.pack('>HHII', 17, 2, 9999, 32) + note[28:]) is None
    assert apple_maker_identifier(b'Other' + note[5:]) is None


def test_heic_mpvd_structure_and_shared_resource(tmp_path: Path):
    from photo_search.media.live_photo import _candidate_from_xmp

    video = b'video-data'
    xml = v10(len(video), padding=8).replace('image/jpeg', 'image/heic')
    prefix = box(b'ftyp', b'heic\0\0\0\0') + box(b'meta', b'data')
    path = tmp_path / 'photo.heic'
    path.write_bytes(prefix + box(b'mpvd', video))
    with path.open('rb') as stream:
        candidate = _candidate_from_xmp(stream, xml.encode(), size=path.stat().st_size, primary_mime='image/heic')
    assert candidate is not None and candidate.offset == len(prefix) + 8
    path.write_bytes(prefix + box(b'free', video))
    with path.open('rb') as stream:
        assert _candidate_from_xmp(stream, xml.encode(), size=path.stat().st_size, primary_mime='image/heic') is None

    xml = v10(0).replace('<r:li><co:Item i:Mime="video/mp4"',
                          '<r:li><co:Item i:Mime="video/mp4" i:Semantic="Other" i:Length="5"/></r:li><r:li><co:Item i:Mime="video/mp4"')
    path = image(tmp_path / 'shared.jpg', xml)
    candidate = jpeg_motion_candidate(path)
    assert candidate is not None and candidate.length == 5


def test_integer_outside_sqlite_range_is_rejected(tmp_path: Path):
    path = tmp_path / 'huge.jpg'
    xml = v10().replace('c:MotionPhoto="1"', 'c:MotionPhotoPresentationTimestampUs="9999999999999999999" c:MotionPhoto="1"')
    assert jpeg_motion_candidate(image(path, xml)) is None


def test_heic_motion_metadata_through_installed_decoder(tmp_path: Path):
    import pillow_heif
    from PIL import Image

    from photo_search.media.live_photo import heic_motion_candidate

    video = b'video-data'
    xml = v10(len(video), padding=8).replace('image/jpeg', 'image/heic').encode()
    path = tmp_path / 'motion.heic'
    pillow_heif.from_pillow(Image.new('RGB', (32, 32), 'red')).save(path, xmp=xml)
    prefix_size = path.stat().st_size
    with path.open('ab') as stream:
        stream.write(box(b'mpvd', video))
    candidate = heic_motion_candidate(path)
    assert candidate is not None and candidate.offset == prefix_size + 8
    assert candidate.length == len(video)


def test_oversized_images_fail_closed(monkeypatch, tmp_path: Path):
    from PIL import Image

    from photo_search.media.live_photo import apple_still_identifier, heic_motion_candidate

    def bomb(*args, **kwargs):
        raise Image.DecompressionBombError('synthetic')

    monkeypatch.setattr(Image, 'open', bomb)
    assert apple_still_identifier(tmp_path / 'image.heic') is None
    assert heic_motion_candidate(tmp_path / 'image.heic') is None


def test_zero_length_shared_primary_resource(tmp_path: Path):
    xml = v10().replace('<r:li><co:Item i:Mime="video/mp4"',
                        '<r:li><co:Item i:Mime="image/jpeg" i:Semantic="Other" i:Length="0"/></r:li><r:li><co:Item i:Mime="video/mp4"')
    candidate = jpeg_motion_candidate(image(tmp_path / 'shared.jpg', xml))
    assert candidate is not None and candidate.length == 5


def test_heic_extended_mpvd_header(tmp_path: Path):
    from photo_search.media.live_photo import _candidate_from_xmp

    video = b'video-data'
    xml = v10(len(video), padding=16).replace('image/jpeg', 'image/heic')
    prefix = box(b'ftyp', b'heic\0\0\0\0') + box(b'meta', b'data')
    path = tmp_path / 'photo.heic'
    path.write_bytes(prefix + (1).to_bytes(4, 'big') + b'mpvd' + (len(video) + 16).to_bytes(8, 'big') + video)
    with path.open('rb') as stream:
        candidate = _candidate_from_xmp(stream, xml.encode(), size=path.stat().st_size, primary_mime='image/heic')
    assert candidate is not None and candidate.offset == len(prefix) + 16
    with path.open('rb') as stream:
        assert _candidate_from_xmp(stream, xml.replace('Padding="16"', 'Padding="8"').encode(), size=path.stat().st_size, primary_mime='image/heic') is None


def test_secondary_zero_padding_is_accepted_without_changing_layout(tmp_path: Path):
    path = tmp_path / 'photo.jpg'
    xml = v10().replace('i:Length="5"', 'i:Length="5" i:Padding="0"')
    assert jpeg_motion_candidate(image(path, xml)) is not None
    assert jpeg_motion_candidate(image(path, xml.replace('i:Padding="0"/></r:li></r:Seq>', 'i:Padding="1"/></r:li></r:Seq>'))) is None


def test_undeclared_gap_is_bounded_and_not_allowed_for_nonzero_padding(tmp_path: Path):
    from photo_search.media.live_photo import MAX_UNDECLARED_JPEG_GAP

    path = tmp_path / 'photo.jpg'
    for gap in (b'opaque metadata', b'x' * MAX_UNDECLARED_JPEG_GAP):
        candidate = jpeg_motion_candidate(image(path, v10(), padding=gap))
        assert candidate is not None
        assert path.read_bytes()[candidate.offset:candidate.offset + candidate.length] == b'VIDEO'
    assert jpeg_motion_candidate(image(path, v10(), padding=b'x' * (MAX_UNDECLARED_JPEG_GAP + 1))) is None
    assert jpeg_motion_candidate(image(path, v10(padding=3), padding=b'opaque extra')) is None
    assert jpeg_motion_candidate(image(path, v1(), padding=b'opaque extra')) is None


def test_gap_fallback_rejects_fake_eoi_inside_app_and_stuffed_scan(tmp_path: Path):
    path = tmp_path / 'photo.jpg'
    image(path, v10(), padding=b'opaque gap')
    raw = path.read_bytes()
    raw = raw.replace(b'pixels\xff\xd9', b'pixels\xff\x00\xd9')
    fake_app = b'\xff\xe2\x00\x06\xff\xd9xx'
    path.write_bytes(raw[:2] + fake_app + raw[2:])
    assert jpeg_motion_candidate(path) is None


def test_gap_fallback_handles_stuffed_restart_and_multiple_scans(tmp_path: Path):
    path = tmp_path / 'photo.jpg'
    image(path, v10(), padding=b'opaque')
    raw = path.read_bytes().replace(b'pixels\xff\xd9', b'a\xff\x00\xd9b\xff\xd0c\xff\xda\x00\x02d\xff\xd9')
    path.write_bytes(raw)
    assert jpeg_motion_candidate(path) is not None


def test_gap_fallback_does_not_prove_video_valid(tmp_path: Path):
    from photo_search.media.live_photo import has_video_container

    path = image(tmp_path / 'photo.jpg', v10(), padding=b'opaque gap')
    candidate = jpeg_motion_candidate(path)
    assert candidate is not None
    assert not has_video_container(path, candidate)
