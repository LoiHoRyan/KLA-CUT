"""Điều khiển track, chỉnh màu và công cụ trim timeline."""
import math
from . import project as P
from .color_adjust import FIELDS
from .commands import command, S, N, B, A, Ctx

FILTERS = {'none': {}, 'mono': {'saturation': 0}, 'vivid': {'saturation': 1.35, 'contrast': 1.08},
           'soft': {'contrast': 0.92, 'brightness': 0.03}, 'warm': {'saturation': 1.1, 'brightness': 0.025}}


@command('track_set', 'Khóa, ẩn hình, tắt âm hoặc solo track.',
         {'track': S('ID track'), 'locked': B('khóa sửa'), 'hidden': B('ẩn hình'),
          'mute': B('tắt tiếng'), 'solo': B('solo âm thanh')}, ['track'])
def track_set(ctx: Ctx, track, **kw):
    t = P.get_track(ctx.p, track)
    t.update(kw)
    ctx.label = f'Thuộc tính track {track}'
    return {k: t.get(k, False) for k in ('locked', 'hidden', 'mute', 'solo')}


def _lut_keys():
    from .luts import LUTS
    return list(LUTS)


@command('clip_color', 'Bộ lọc và chỉnh màu clip. preset: none | mono | vivid | soft | warm, hoặc '
         '1 trong 50 bộ lọc LUT màu (Điện ảnh cine_*, Vlog vlog_*, Cưới wed_* — xem luts.LUTS); strength = độ mạnh LUT '
         '0–100 (%). clear_lut=true: chỉ gỡ LUT. all=true: áp cho mọi clip hình trên track video chính.',
         {'clip': S('ID clip (bỏ trống khi all=true)'), 'preset': S('tên bộ lọc'),
          'strength': N('độ mạnh bộ lọc LUT 0–100 (%), mặc định 100'), 'all': B('áp cho mọi clip trên V1'),
          'clear_lut': B('gỡ LUT và giữ các thông số màu'),
          'input_lut': S('LUT đầu vào (như Input LUT của Premiere, vd Log -> Rec.709), áp TRƯỚC mọi chỉnh màu; '
                         'chuỗi rỗng = gỡ'),
          **{key: N(f"{field.label} ({field.lo:g} đến {field.hi:g})") for key, field in FIELDS.items()}}, [])
def clip_color(ctx: Ctx, clip=None, preset=None, strength=None, all=False, clear_lut=False, input_lut=None, **kw):
    from . import luts
    if all:
        base = next(t for t in ctx.p['tracks'] if t['kind'] == 'video')
        targets = [c for c in base['clips'] if c.get('media')]
        if not targets:
            raise ValueError('Track video chính chưa có clip.')
    else:
        if not clip:
            raise ValueError("Cần 'clip' hoặc all=true.")
        t, c = P.find_clip(ctx.p, clip)
        if t['kind'] != 'video':
            raise ValueError('Chỉnh màu cần clip hình.')
        targets = [c]
    use_lut = preset is not None and preset not in FILTERS and luts.is_available(preset)
    if preset is not None and preset not in FILTERS and not use_lut:
        raise ValueError('Bộ lọc không hợp lệ.')
    if clear_lut and (preset is not None or strength is not None):
        raise ValueError('Gỡ LUT không dùng cùng preset hoặc strength.')
    if input_lut and not luts.is_available(input_lut):
        raise ValueError('LUT đầu vào không có trên máy — nhập file .cube / .3dl trước.')
    if strength is not None and not (math.isfinite(float(strength)) and 0 <= float(strength) <= 100):
        raise ValueError('strength ngoài khoảng 0..100.')
    for key, value in kw.items():
        field = FIELDS.get(key)
        if not field:
            raise ValueError(f'Không có thông số chỉnh màu {key}.')
        lo, hi = field.lo, field.hi
        if not math.isfinite(float(value)) or not lo <= float(value) <= hi:
            raise ValueError(f'{key} ngoài khoảng {lo}..{hi}.')
    for c in targets:
        if use_lut:                              # LUT: giữ chỉnh sáng/tương phản/bão hòa đang có
            values = dict(c.get('color_adjust', {}))
            c['lut'] = {'name': preset, 'strength': round(float(strength if strength is not None else 100) / 100, 3)}
        elif preset is not None:
            values = dict(FILTERS[preset])
            c.pop('lut', None)
        else:
            values = dict(c.get('color_adjust', {}))
            if strength is not None and c.get('lut'):
                c['lut']['strength'] = round(float(strength) / 100, 3)
        if clear_lut:
            c.pop('lut', None)
        if input_lut is not None:
            if input_lut:
                c['input_lut'] = {'name': input_lut}
            else:
                c.pop('input_lut', None)
        for key, value in kw.items():
            values[key] = float(value)
        c['color_adjust'] = values
    if ctx.sess is not None:                    # LUT nhập ngoài: chép vào dự án để mang sang máy khác vẫn đúng màu
        for key in {preset if use_lut else None, input_lut or None} - {None}:
            if key.startswith('imported_'):
                luts.copy_to_project(key, ctx.sess.dir)
    ctx.label = (f"Bộ lọc {luts.label(preset)}" if use_lut else 'Chỉnh màu clip') + (f" x{len(targets)}" if all else "")
    c0 = targets[0]
    return {'clip': clip or c0.get('id'), 'clips': len(targets), 'color_adjust': c0['color_adjust'],
            'lut': c0.get('lut'), 'input_lut': c0.get('input_lut')}


@command("motion_tracking_save", "Lưu vùng và keyframe theo thời gian nguồn của clip video.",
         {"clip": S("ID clip video"), "targets": A("Danh sách đối tượng", {"type": "object"})},
         ["clip", "targets"])
def motion_tracking_save(ctx: Ctx, clip, targets):
    from .motion_tracking import validate_tracks

    track, source = P.find_clip(ctx.p, clip)
    if track["kind"] != "video" or ctx.p["media"].get(source.get("media"), {}).get("kind") != "video":
        raise ValueError("Chọn clip video để lưu theo dõi chuyển động.")
    if track.get("locked"):
        raise ValueError("Track video đang khóa.")
    if targets:
        source["motion_tracking"] = validate_tracks(targets)
    else:
        source.pop("motion_tracking", None)
    ctx.label = f"Lưu theo dõi chuyển động · {clip}"
    return {"clip": clip, "targets": len(targets)}


FX_KINDS = ('trans', 'lut', 'color', 'kb', 'speed')


@command('clip_fx_clear', 'Gỡ hiệu ứng khỏi 1 hay nhiều clip (1 lần Hoàn tác): trans = chuyển cảnh, lut = bộ lọc LUT, '
         'color = chỉnh sáng/tương phản/bão hòa (gồm bộ lọc cơ bản), kb = Ken Burns, speed = tốc độ về 1x. '
         'what bỏ trống = gỡ tất cả.',
         {'clips': A('mã clip', {'type': 'string'}),
          'what': A('loại hiệu ứng: trans | lut | color | kb | speed', {'type': 'string'})}, ['clips'])
def clip_fx_clear(ctx: Ctx, clips, what=None):
    kinds = [str(k) for k in (what or FX_KINDS)]
    bad = [k for k in kinds if k not in FX_KINDS]
    if bad:
        raise ValueError(f"Loại hiệu ứng không hợp lệ: {bad} (có: {list(FX_KINDS)})")
    ids = [clips] if isinstance(clips, str) else list(clips)
    pairs = [P.find_clip(ctx.p, cid) for cid in ids]
    done = 0
    for tr, c in pairs:
        if 'trans' in kinds and c.pop('trans_in', None) is not None:
            done += 1
        if 'lut' in kinds and c.pop('lut', None) is not None:
            done += 1
        if 'color' in kinds and c.get('color_adjust'):
            c['color_adjust'] = {}
            done += 1
        if 'kb' in kinds and c.pop('kenburns', None) is not None:
            done += 1
        if 'speed' in kinds and abs(float(c.get('speed', 1.0) or 1.0) - 1.0) > 1e-6:
            new_end = float(c['start']) + (float(c['src_out']) - float(c['src_in']))
            nxt = [o for o in tr['clips'] if o is not c and float(o['start']) >= float(c['start']) - 1e-6
                   and float(o['start']) < new_end - 1e-3]
            if nxt:
                raise ValueError(f"Clip {c['id']} về tốc độ 1x sẽ dài tới {new_end:.2f}s, đè lên {nxt[0]['id']} — "
                                 "dời clip sau ra trước hoặc chỉnh tốc độ ở Thuộc tính")
            c['speed'] = 1.0
            done += 1
    ctx.label = f"Gỡ hiệu ứng ({done}) trên {len(pairs)} clip"
    return {'removed': done, 'clips': ids, 'what': kinds}


@command('clip_slip', 'Trượt nội dung nguồn, giữ nguyên vị trí và thời lượng clip.',
         {'clip': S('ID clip'), 'offset': N('dịch giây trong nguồn')}, ['clip', 'offset'])
def clip_slip(ctx: Ctx, clip, offset):
    _, c = P.find_clip(ctx.p, clip)
    if 'media' not in c or ctx.media(c['media'])['kind'] == 'image':
        raise ValueError('Trượt nguồn chỉ dùng với video hoặc audio.')
    a, b = c['src_in'] + offset, c['src_out'] + offset
    if not math.isfinite(offset) or a < 0 or b > ctx.media(c['media'])['duration']:
        raise ValueError('Không đủ footage nguồn để trượt.')
    c.update(src_in=a, src_out=b)
    return {'clip': clip, 'src_in': a, 'src_out': b}


@command('clip_roll', 'Dịch chỗ nối giữa clip và clip kế tiếp, giữ tổng thời lượng.',
         {'clip': S('clip bên trái'), 'offset': N('dịch chỗ nối theo giây')}, ['clip', 'offset'])
def clip_roll(ctx: Ctx, clip, offset):
    t, c = P.find_clip(ctx.p, clip)
    clips = sorted(t['clips'], key=lambda x: x['start'])
    i = clips.index(c)
    if i + 1 >= len(clips):
        raise ValueError('Cần clip kế tiếp liền kề.')
    nxt = clips[i + 1]
    if 'src_in' not in c or 'src_in' not in nxt or abs(P.clip_end(c) - nxt['start']) > 0.01:
        raise ValueError('Cần hai clip media liền kề.')
    end = c['src_out'] + offset * c.get('speed', 1)
    begin = nxt['src_in'] + offset * nxt.get('speed', 1)
    if not math.isfinite(offset) or not c['src_in'] < end <= ctx.media(c['media'])['duration'] or not 0 <= begin < nxt['src_out']:
        raise ValueError('Không đủ footage để dịch chỗ nối.')
    c['src_out'] = end
    nxt.update(src_in=begin, start=nxt['start'] + offset)
    return {'clip': clip, 'next': nxt['id']}


@command('avatar_add', 'Tạo avatar ảnh kèm giọng đọc tiếng Việt; không nhép môi.',
         {'path': S('ảnh avatar'), 'text': S('lời đọc'), 'start': N('giây bắt đầu')}, ['path', 'text'])
def avatar_add(ctx: Ctx, path, text, start=0):
    from pathlib import Path
    from .commands import tts_add, _add_clip
    from .commands_vlog import _import_path, _ensure_track
    if not math.isfinite(float(start)) or start < 0 or not text.strip():
        raise ValueError('Cần lời đọc và thời điểm bắt đầu hợp lệ.')
    mid = _import_path(ctx, Path(path))
    if ctx.media(mid)['kind'] != 'image':
        raise ValueError('Avatar cần file ảnh.')
    voice = tts_add(ctx, text=text, start=start)
    track = _ensure_track(ctx, 'video', 'VA', 'Avatar ảnh')
    clip = _add_clip(ctx, mid, track=track['id'], start=start, src_in=0, src_out=voice['duration'],
                     mute=True, fit='contain', name='Avatar ảnh', pip={'x': 0.78, 'y': 0.45, 'scale': 0.35})
    ctx.label = 'Thêm avatar ảnh và giọng đọc'
    return {'clip': clip['id'], 'voice': voice['id'], 'duration': voice['duration']}
