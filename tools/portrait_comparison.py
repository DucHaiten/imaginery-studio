#!/usr/bin/env python3
"""Place actual reference, R19 and new native images in a 2400 px comparison.

No image synthesis, retouching, cropping, face registration or color adjustment.
Relative --delivery paths resolve under --benchmark. Every input must exist.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--benchmark', type=Path, required=True)
    parser.add_argument('--delivery', type=Path, required=True,
                        help='Absolute path, or an attempt delivery path relative to --benchmark')
    parser.add_argument('--output', type=Path, required=True, help='Comparison PNG path')
    args = parser.parse_args()
    benchmark = args.benchmark.resolve()
    delivery = (args.delivery if args.delivery.is_absolute() else benchmark / args.delivery).resolve()
    output = args.output.resolve()
    if output.suffix.lower() != '.png':
        raise ValueError('--output must name a PNG file')
    specs = []
    columns = ['Ảnh gốc', 'v0.3 R19', 'Bản thử mới']
    rows = [('front', 'Chính diện'), ('profile', 'Nghiêng')]
    for row, (view, label) in enumerate(rows):
        paths = [benchmark / 'references' / (view + '.png'),
                 benchmark / 'baseline' / 'v03_rebuilt' / 'project' / 'renders' / ('final_' + view) / 'frame.png',
                 delivery / 'media' / ('Portrait_' + view + '.png')]
        for column, path in enumerate(paths):
            specs.append({'row': row, 'column': column, 'view': view,
                          'row_label': label, 'column_label': columns[column], 'path': str(path)})
    missing = [row['path'] for row in specs if not Path(row['path']).is_file()]
    if missing:
        raise FileNotFoundError('Actual comparison images are not yet available: ' + ', '.join(missing))
    if output in [Path(row['path']) for row in specs]:
        raise ValueError('Output cannot overwrite a source image')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    import numpy as np
    from PIL import Image

    images = []
    for row in specs:
        row['sha256'] = sha(row['path'])
        with Image.open(row['path']) as picture:
            picture.load()
            row['dimensions_px'] = [picture.width, picture.height]
            row['source_mode'] = picture.mode
            images.append(np.array(picture.convert('RGBA' if 'A' in picture.getbands() else 'RGB')))
    # DejaVu Sans includes the Vietnamese characters used by these labels.
    font = font_manager.findfont('DejaVu Sans', fallback_to_default=True)
    font_name = font_manager.FontProperties(fname=font).get_name()
    plt.rcParams.update({'font.family': font_name, 'text.color': '#202428'})
    width, dpi = 2400, 200
    margin, gutter, header, row_label_height, row_gap, footer = 44, 28, 108, 44, 38, 66
    cell_width = (width - 2 * margin - 2 * gutter) / 3
    row_heights = [math.ceil(max(cell_width * s['dimensions_px'][1] / s['dimensions_px'][0]
                                 for s in specs if s['row'] == row)) for row in range(2)]
    required_height = header + 2 * row_label_height + sum(row_heights) + row_gap + footer
    height = dpi * math.ceil(required_height / dpi)
    figure = plt.figure(figsize=(width / dpi, height / dpi), dpi=dpi, facecolor='white')
    for column, label in enumerate(columns):
        x = margin + column * (cell_width + gutter) + cell_width / 2
        figure.text(x / width, 1 - 52 / height, label, ha='center', va='center',
                    fontsize=14, fontweight='bold')
    top = header
    for row, (_, label) in enumerate(rows):
        figure.text(margin / width, 1 - (top + 11) / height, label,
                    ha='left', va='center', fontsize=11, fontweight='bold')
        image_top = top + row_label_height
        for index, spec in enumerate(specs):
            if spec['row'] != row:
                continue
            image_height = cell_width * spec['dimensions_px'][1] / spec['dimensions_px'][0]
            x = margin + spec['column'] * (cell_width + gutter)
            y = height - image_top - (row_heights[row] + image_height) / 2
            rectangle = [x, y, cell_width, image_height]
            axis = figure.add_axes([x / width, y / height, cell_width / width, image_height / height])
            axis.imshow(images[index], interpolation='none', aspect='equal')
            axis.set_xticks([])
            axis.set_yticks([])
            for spine in axis.spines.values():
                spine.set_color('#d7dadd')
                spine.set_linewidth(.5)
            spec['display_rectangle_px_from_bottom_left'] = rectangle
            spec['uniform_display_scale'] = cell_width / spec['dimensions_px'][0]
        top = image_top + row_heights[row] + row_gap
    figure.text(margin / width, 27 / height,
                'Giữ nguyên khung hình và tỷ lệ ảnh; không chỉnh màu, không căn lại khuôn mặt.',
                ha='left', va='center', fontsize=8.5, color='#4d555c')
    if any(sha(row['path']) != row['sha256'] for row in specs):
        raise ValueError('A source image changed while the figure was being prepared')
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=dpi, facecolor='white', bbox_inches=None, pad_inches=0)
    plt.close(figure)
    with Image.open(output) as picture:
        if picture.size != (width, height):
            raise ValueError('Actual comparison output dimensions differ from the layout')
    manifest = {'schema': 'imaginery.portrait-image-comparison/1',
                'created_at_utc': datetime.now(timezone.utc).isoformat(),
                'output': {'path': str(output), 'sha256': sha(output), 'dimensions_px': [width, height]},
                'layout': {'rows': [label for _, label in rows], 'columns': columns,
                           'font': font_name, 'font_path': font, 'dpi': dpi,
                           'margin_px': margin, 'gutter_px': gutter,
                           'image_policy': 'Complete input image at its original aspect ratio, uniformly reduced for display; no crop, registration, retouching, color adjustment or generated content',
                           'raster_interpolation': 'matplotlib imshow none'},
                'images': specs, 'visual_acceptance': 'NOT_ASSESSED'}
    manifest_path = output.with_suffix('.json')
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'path': str(output), 'manifest': str(manifest_path),
                      'sha256': manifest['output']['sha256'], 'dimensions_px': [width, height]}, ensure_ascii=False))


if __name__ == '__main__':
    main()
