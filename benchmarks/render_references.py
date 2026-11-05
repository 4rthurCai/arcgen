"""Render deterministic benchmark wireframes using Pillow's bundled default font."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent


def render(name: str, lines: list[str]) -> None:
    canvas = Image.new('RGB', (1040, 640), '#ffffff')
    draw = ImageDraw.Draw(canvas)
    title_font = ImageFont.load_default(size=26)
    font = ImageFont.load_default(size=20)
    draw.rectangle((24, 24, 1016, 616), outline='#666666', width=2)
    draw.text((48, 46), lines[0], fill='#111111', font=title_font)
    draw.line((48, 90, 992, 90), fill='#aaaaaa', width=2)
    for index, line in enumerate(lines[1:]):
        draw.text((48, 116 + 42 * index), line, fill='#222222', font=font)
    path = ROOT / name / 'reference' / 'layout.png'
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(path)


if __name__ == '__main__':
    render('catalog-filter', [
        'Catalog', 'Search: [                              ]    Category: [All v]',
        '[ Apply ]     [ Clear ]', '',
        'Name                          Category                   Price',
        'Amber Lamp                Lighting                     25.00',
        'Birch Desk                   Furniture                  120.00',
        'Cedar Chair                 Furniture                    45.00',
        'Dune Lamp                  Lighting                     30.00',
    ])
    render('order-details', [
        'Orders / Order details',
        'List (/orders):        Order          Status           Total',
        '                             ORD-101     Pending         31.00',
        '                             ORD-102     Shipped         18.00',
        '                             ORD-103     Cancelled         8.00',
        '', 'Detail (/orders/ORD-101): Order ORD-101     Status: Pending',
        'Item                 Quantity          Unit price          Line total',
        'Notebook             2                    12.50                 25.00',
        'Pen                      3                      2.00                   6.00',
        'Total: 31.00                 [ Back to orders ]',
    ])
    render('profile-preferences', [
        'Profile', 'Display name: [John Doe                         ]',
        'Email:             [john@example.test            ]', '',
        'Theme', '(o) Light     ( ) Dark', '',
        '[ ] Email notifications', '', '[ Save ]',
    ])
