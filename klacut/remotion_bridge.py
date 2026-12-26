"""Cầu nối Python -> Remotion Node.js, đầu ra MP4 dùng được với FFmpeg."""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from .util import CREATE_NO_WINDOW

RUNTIME = Path(__file__).parent / 'remotion_runtime'
TEMPLATES = {'title': 'Tiêu đề động', 'price': 'Thẻ giá', 'explainer': 'Nội dung giải thích'}
CARD_LOOKS = {
    'classic': ('Cổ điển', '#FFFFFF', '#D4FF3A', '#101214'),
    'neon': ('Neon KLACUT · theo ảnh mẫu', '#F4FAFF', '#009DFF', '#061320'),
    'sale': ('Khuyến mãi', '#FFF4E0', '#FF7948', '#28151B'),
    'editorial': ('Tạp chí', '#1C2B27', '#127966', '#F4EEE1'),
    'reference': ('Theo bảng màu ảnh tham chiếu', '#F4FAFF', '#009DFF', '#061320'),
    'reference_image': ('Dùng nguyên ảnh tham chiếu', '#F4FAFF', '#009DFF', '#061320'),
}
CAMERA_MOVES = {
    'none': 'Không chuyển động', 'in': 'Phóng vào', 'out': 'Lùi ra',
    'panL': 'Lia trái', 'panR': 'Lia phải', 'up': 'Lia lên', 'down': 'Lia xuống',
}
PRICE_STYLES = {
    'flat': ('Chữ phẳng', None),
    'gold_3d': ('Vàng 3D', 't01'),
    'silver_3d': ('Bạc 3D', 't02'),
}


def status():
    return {'node': shutil.which('node'), 'installed': (RUNTIME / 'node_modules/@remotion/renderer/package.json').exists(),
            'runtime': str(RUNTIME), 'templates': TEMPLATES}


def _prepare_typography(props: dict, public: Path, family: str | None, style: str) -> None:
    bold = None
    if family:
        from . import fonts

        props['fontFamily'] = family
        bold = fonts.pick_face(family, bold=True)
        plain = fonts.pick_face(family)
        face_files = []
        for weight, face in ((400, plain), (800, bold)):
            source = Path(face['path']) if face else None
            if source and source.suffix.lower() in ('.ttf', '.otf') and source.is_file():
                filename = f'card-font-{weight}{source.suffix.lower()}'
                shutil.copyfile(source, public / filename)
                face_files.append({'file': filename, 'weight': weight})
        if face_files:
            props['fontFiles'] = face_files
    preset = PRICE_STYLES[style][1]
    if preset:
        from . import text3d, text3d_presets

        if family and (not bold or not Path(bold['path']).is_file()):
            raise ValueError(f'Không tìm thấy file của font {family} để tạo chữ 3D.')
        text = str(props.get('title') or '').strip()
        lines = text.splitlines()
        if not lines or len(text) > 60 or len(lines) > 3:
            raise ValueError('Thẻ giá 3D cần nội dung từ 1 đến 60 ký tự, tối đa 3 dòng.')
        width, height = props['width'], props['height']
        longest = max(len(line) for line in lines)
        custom_size = props['placement']['title_size']
        size = max(2 if custom_size else 12,
                   min(480 if custom_size else 320, round(width * 2 * (custom_size or 125) / 1080),
                       int(width * 1.65 / longest), int(height * 0.7 / len(lines))))
        params = text3d_presets.resolve(preset, text=text)
        if bold:
            params.update(font=bold['path'], font_index=bold['index'])
        filename = 'card-price-3d.png'
        image = text3d.render(params, public / filename, size=size)
        props['priceImage'] = {'file': filename, 'width': image.width / 2}


def render(assets: Path, settings: dict, **props):
    state = status()
    if not state['node'] or not state['installed']:
        raise RuntimeError('Chưa cài Remotion. Cài Node.js rồi chạy install_remotion.bat trong thư mục KLACUT.')
    if props.get('template', 'title') not in TEMPLATES:
        raise ValueError('Mẫu Remotion không hợp lệ: title, price hoặc explainer.')
    family = props.pop('font', None)
    if family is not None and (not isinstance(family, str) or not 0 < len(family.strip()) <= 128
                               or not family.isprintable()):
        raise ValueError('Tên font Remotion không hợp lệ.')
    style = props.pop('price_style', 'flat')
    if style not in PRICE_STYLES or (style != 'flat' and props.get('template') != 'price'):
        raise ValueError('Kiểu chữ 3D chỉ dùng cho mẫu Thẻ giá.')
    duration = float(props.get('duration', 3))
    if not math.isfinite(duration) or not 0.5 <= duration <= 60:
        raise ValueError('Thời lượng Remotion phải từ 0.5 đến 60 giây.')
    enter_seconds = props.pop('enter_seconds', None)
    direction = props.pop('enter_direction', 'left')
    camera_move = props.pop('camera_move', 'none')
    if camera_move not in CAMERA_MOVES:
        raise ValueError('Chuyển động máy quay không hợp lệ.')
    if camera_move != 'none' and not (enter_seconds is not None and float(enter_seconds) > 0):
        raise ValueError('Chuyển động máy quay cần thời gian bay vào lớn hơn 0.')
    if enter_seconds is not None:
        enter_seconds = float(enter_seconds)
        if not 0 <= enter_seconds <= duration - 0.5 + 1e-9:
            raise ValueError('Thời gian bay vào phải chừa ít nhất 0,5 giây đứng yên.')
        if direction not in ('left', 'right', 'top', 'bottom'):
            raise ValueError('Hướng bay vào không hợp lệ.')
        fps = int(settings['fps'])
        props['motion'] = {'direction': direction, 'enterFrames': math.floor(enter_seconds * fps + 0.5),
                           'camera': camera_move}
    look = props.get('look', 'classic')
    if look not in CARD_LOOKS:
        raise ValueError('Phong cách đồ họa không hợp lệ.')
    reference_image = props.pop('reference_image', None)
    if look == 'reference_image' and not reference_image:
        raise ValueError('Hãy chọn một ảnh tham chiếu.')
    if 'text_color' in props:
        props['textColor'] = props.pop('text_color')
    if look != 'classic':
        _, text_color, accent, background = CARD_LOOKS[look]
        props.setdefault('textColor', text_color)
        props.setdefault('accent', accent)
        props.setdefault('background', background)
    for key in ('accent', 'background', 'textColor'):
        if key == 'background' and props.get(key) == 'transparent':
            continue
        if key in props and not re.fullmatch(r'#[0-9a-fA-F]{6}', props[key]):
            raise ValueError(f'{key} phải là màu #RRGGBB.')
    placement = {}
    for key, default, minimum, maximum in (
        ('position_x', 50, 0, 100), ('position_y', 50, 0, 100), ('scale_percent', 100, 10, 300),
        ('rotation', 0, -180, 180), ('title_size', 0, 0, 240), ('subtitle_size', 0, 0, 160),
    ):
        value = float(props.pop(key, default))
        if not minimum <= value <= maximum:
            raise ValueError(f'{key} phải từ {minimum} đến {maximum}.')
        placement[key] = value
    props['placement'] = placement
    props.update(width=int(settings['width']), height=int(settings['height']), fps=int(settings['fps']), duration=duration)
    output_dir = Path(assets) / 'remotion'
    output_dir.mkdir(parents=True, exist_ok=True)
    extension = 'mov' if props.get('background') == 'transparent' else 'mp4'
    output = output_dir / f'card_{uuid.uuid4().hex}.{extension}'
    with tempfile.TemporaryDirectory(prefix='klacut_remotion_') as tmp:
        folder = Path(tmp)
        public = folder / 'public'
        public.mkdir()
        if look == 'reference_image':
            from PIL import Image, ImageOps

            with Image.open(reference_image) as source:
                image = ImageOps.exif_transpose(source).convert('RGBA')
                image.thumbnail((props['width'], props['height']), Image.Resampling.LANCZOS)
                image.save(public / 'reference.png')
            props['referenceImage'] = {'width': image.width, 'height': image.height}
        else:
            _prepare_typography(props, public, family.strip() if family else None, style)
        request = folder / 'request.json'
        request.write_text(json.dumps({'output': str(output.resolve()), 'props': props, 'public': str(public)},
                                      ensure_ascii=False), encoding='utf-8')
        try:
            result = subprocess.run([state['node'], str(RUNTIME / 'render.mjs'), str(request)],
                                    cwd=RUNTIME, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                    creationflags=CREATE_NO_WINDOW, timeout=1800)
        except subprocess.TimeoutExpired as e:
            raise RuntimeError('Remotion vượt quá thời gian render 30 phút.') from e
    if result.returncode:
        raise RuntimeError('Remotion render lỗi:\n' + result.stderr[-3000:])
    if not output.is_file() or output.stat().st_size == 0:
        raise RuntimeError('Remotion chưa tạo được file video.')
    metadata = json.loads(result.stdout.strip().splitlines()[-1])
    return {'out': str(output.resolve()), 'duration': metadata['duration'],
            'width': metadata['width'], 'height': metadata['height']}
