"""Công cụ Remotion dùng chung cho GUI, CLI và MCP."""
import math
from pathlib import Path

from . import remotion_bridge as R
from .commands import B, N, S, Ctx, command, _add_clip, _brief
from .commands_vlog import _ensure_track, _import_path


@command('remotion_status', 'Kiểm tra Node.js, Remotion và các mẫu có sẵn.', kind='query')
def remotion_status(ctx: Ctx):
    return R.status()


@command('remotion_attach', 'Nhập video Remotion đã render và chèn vào lớp video phụ (Undo được).',
         {'path': S('file MP4 hoặc MOV'), 'start': N('giây bắt đầu')}, ['path'])
def remotion_attach(ctx: Ctx, path, start=0):
    if not math.isfinite(float(start)) or float(start) < 0:
        raise ValueError('Vị trí bắt đầu phải là số không âm.')
    mid = _import_path(ctx, Path(path))
    track = _ensure_track(ctx, 'video', 'VR', 'Remotion')
    clip = _add_clip(ctx, mid, track=track['id'], start=float(start), mute=True, fit='contain')
    ctx.label = 'Thêm video Remotion'
    return _brief(clip)


@command('remotion_render', 'Tạo video đồ họa động bằng Remotion: title, price, explainer. Có thể chèn lên timeline.',
         {'template': S('title | price | explainer'), 'title': S('tiêu đề tiếng Việt'),
          'subtitle': S('nội dung phụ'), 'duration': N('0.5-60 giây'), 'start': N('vị trí chèn'),
          'enter_seconds': N('thời gian bay vào, phần còn lại đứng yên'),
          'enter_direction': S('left | right | top | bottom'),
          'camera_move': S('none | in | out | panL | panR | up | down'),
          'look': S('classic | neon | sale | editorial | reference | reference_image'), 'text_color': S('#RRGGBB'),
          'reference_image': S('đường dẫn ảnh cho kiểu reference_image'),
          'position_x': N('vị trí ngang theo % khung'), 'position_y': N('vị trí dọc theo % khung'),
          'scale_percent': N('tỷ lệ đồ họa theo %'), 'rotation': N('góc xoay theo độ'),
          'title_size': N('cỡ chữ chính ở khung rộng 1080 px, 0 dùng cỡ mẫu'),
          'subtitle_size': N('cỡ chữ phụ ở khung rộng 1080 px, 0 dùng cỡ mẫu'),
          'font': S('tên họ font trên máy'), 'price_style': S('flat | gold_3d | silver_3d (cho thẻ giá)'),
          'accent': S('#RRGGBB'), 'background': S('#RRGGBB hoặc transparent'), 'add': B('chèn vào timeline, mặc định true')},
         ['title'], 'action')
def remotion_render(ctx: Ctx, title, template='title', subtitle='', duration=3, start=0,
                    accent=None, background=None, add=True, font=None, price_style='flat',
                    enter_seconds=None, enter_direction='left', camera_move='none', look='classic', text_color=None,
                    position_x=50, position_y=50, scale_percent=100, rotation=0, title_size=0, subtitle_size=0,
                    reference_image=None):
    if not math.isfinite(float(start)) or float(start) < 0:
        raise ValueError('Vị trí bắt đầu phải là số không âm.')
    motion = {} if enter_seconds is None else dict(enter_seconds=enter_seconds, enter_direction=enter_direction)
    if camera_move != 'none':
        motion['camera_move'] = camera_move
    appearance = {key: value for key, value in
                  (('look', look), ('text_color', text_color), ('accent', accent), ('background', background),
                   ('reference_image', reference_image))
                  if value is not None}
    result = R.render(ctx.sess.assets, ctx.p['settings'], template=template, title=title,
                      subtitle=subtitle, duration=duration,
                      font=font, price_style=price_style, position_x=position_x, position_y=position_y,
                      scale_percent=scale_percent, rotation=rotation, title_size=title_size,
                      subtitle_size=subtitle_size, **motion, **appearance)
    if add:
        result['clip'] = ctx.sess.execute('remotion_attach', {'path': result['out'], 'start': start}, actor=ctx.actor)
    return result
