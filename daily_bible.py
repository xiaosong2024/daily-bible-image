from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont
import requests, re, os, datetime, sys, traceback

BASE = 'http://caipu360.vip/'
ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, 'output')
LOG = os.path.join(ROOT, 'logs')
os.makedirs(OUT, exist_ok=True)
os.makedirs(LOG, exist_ok=True)

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept-Language': 'zh-CN,zh;q=0.9'
}


def log(msg):
    line = f"[{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(os.path.join(LOG, 'daily_bible.log'), 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def fetch(url, timeout=25):
    r = requests.get(url, headers=HEADERS, timeout=timeout)
    r.raise_for_status()
    r.encoding = r.apparent_encoding or 'utf-8'
    return r.text


def find_today_pid(today=None):
    today = today or datetime.date.today()
    target = f"{today.month}月{today.day}日"
    html = fetch(BASE)
    soup = BeautifulSoup(html, 'lxml')
    candidates = []
    for a in soup.find_all('a', href=True):
        text = re.sub(r'\s+', ' ', a.get_text(' ', strip=True))
        href = a['href']
        if target in text and 'pid=' in href:
            m = re.search(r'pid=(\d+)', href)
            if m:
                candidates.append((m.group(1), text, href))
    if candidates:
        return candidates[0][0], candidates[0][1], candidates[0][2]

    # 首页只保留最近几天；若当天不在首页，尝试当月列表页。
    month_tid = {1:375,2:403,3:453,4:482,5:483,6:484,7:485,8:486,9:487,10:488,11:489,12:490}
    tid = month_tid.get(today.month)
    if tid:
        html = fetch(f'{BASE}index.aspx?tid={tid}')
        soup = BeautifulSoup(html, 'lxml')
        for a in soup.find_all('a', href=True):
            text = re.sub(r'\s+', ' ', a.get_text(' ', strip=True))
            href = a['href']
            if target in text and 'pid=' in href:
                m = re.search(r'pid=(\d+)', href)
                if m:
                    return m.group(1), text, href
    raise RuntimeError(f'未在首页或当月列表找到 {target} 的详情链接')


def clean_text(soup):
    candidates = []
    candidates.extend(soup.find_all('div', id=re.compile(r'^content_box-')))
    candidates.extend(soup.find_all('div', class_=re.compile(r'e_box|d_gridCell|p_gridCell|p_proBox|p_proContainer', re.I)))
    candidates.extend(soup.find_all('div', class_='p_products'))

    best = None
    best_len = 0
    for box in candidates:
        clone = box
        for bad in clone.find_all(['a', 'script', 'style']):
            bad.decompose()
        text = clone.get_text('\n', strip=True)
        score = len(re.sub(r'\s+', '', text))
        if score > best_len:
            best = clone
            best_len = score
    if best is None:
        best = soup
    for bad in best.find_all(['a', 'script', 'style']):
        bad.decompose()

    def clean_line(text):
        text = text.replace('\xa0', ' ')
        text = re.sub(r'\s+', ' ', text).strip()
        return text

    def is_noise(line):
        return (
            not line
            or line in {'主页--', '点这里-选月份'}
            or ('返回主页' in line and len(line) < 30)
        )

    # 原文用 <p class="MsoNormal"> 表示真实段落；段落内部的多个 <span>
    # 只是字体/样式拆分，不能按 span 换行。
    paragraphs = []
    for p in best.find_all('p'):
        line = clean_line(p.get_text(' ', strip=True))
        if not is_noise(line):
            paragraphs.append(line)

    # 某些页面可能没有标准 <p>，回退到按块级文本行提取。
    if len(''.join(paragraphs)) < 300:
        paragraphs = []
        for line in best.get_text('\n', strip=True).splitlines():
            line = clean_line(line)
            if not is_noise(line):
                paragraphs.append(line)

    # 小标题在原文中可能独立成段；保留独立段落。
    heading_words = {'思念灵', '藉着祷告将心思置于灵'}
    lines = []
    for line in paragraphs:
        if line in heading_words:
            lines.append(line)
        elif lines and len(line) <= 8 and not re.search(r'[。！？；：”）]', lines[-1]):
            lines[-1] = lines[-1] + line
        else:
            lines.append(line)

    return lines


def wrap_by_chars(text, chars_per_line=15):
    out = []
    for para in text.split('\n'):
        para = para.strip()
        if not para:
            out.append('')
            continue
        for i in range(0, len(para), chars_per_line):
            out.append(para[i:i + chars_per_line])
    return out


def make_image(title, lines, url, date_str):
    W = 1080
    margin = 56
    content_w = W - margin * 2
    font_path = r'C:\Windows\Fonts\msyh.ttc'
    title_font = ImageFont.truetype(font_path, 46)
    date_font = ImageFont.truetype(font_path, 28)
    small_font = ImageFont.truetype(font_path, 24)

    wrapped = []
    for index, line in enumerate(lines):
        if index > 0:
            wrapped.append('')
        wrapped.extend(wrap_by_chars(line, 15))

    # 让 15 个字符尽量铺满版心；目标宽度为版心的 96%，保留少量呼吸感。
    sample = '字' * 15
    target_w = content_w * 0.96
    body_size = 72
    while body_size > 28:
        candidate = ImageFont.truetype(font_path, body_size)
        tmp = Image.new('RGB', (10, 10))
        draw = ImageDraw.Draw(tmp)
        if draw.textlength(sample, font=candidate) <= target_w:
            break
        body_size -= 1
    body_font = ImageFont.truetype(font_path, body_size)
    measure_img = Image.new('RGB', (10, 10))
    measure_draw = ImageDraw.Draw(measure_img)
    sample_w = measure_draw.textlength(sample, font=body_font)
    print(f'LAYOUT body_size={body_size} content_w={content_w} target_w={target_w:.1f} sample_w={sample_w:.1f}')

    line_h = int(body_size * 1.55)
    paragraph_gap = 60
    title_h = 70
    date_h = 42
    footer_h = 70
    content_height = 0
    for line in wrapped:
        content_height += paragraph_gap if line == '' else line_h

    H = margin * 2 + title_h + date_h + content_height + footer_h
    img = Image.new('RGB', (W, H), '#fbfaf6')
    d = ImageDraw.Draw(img)
    y = margin
    d.text((margin, y), title, font=title_font, fill='#222222')
    y += title_h
    d.text((margin, y), date_str, font=date_font, fill='#777777')
    y += date_h + 18
    d.line((margin, y, W - margin, y), fill='#d8d2c4', width=2)
    y += 34
    for line in wrapped:
        if line == '':
            y += paragraph_gap
            continue
        d.text((margin, y), line, font=body_font, fill='#2b2b2b')
        y += line_h
    y += 28
    d.text((margin, y), url, font=small_font, fill='#999999')
    return img


def save_outputs(lines, url, title, date_str):
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    img_path = os.path.join(OUT, f'bible_{stamp}.png')
    txt_path = os.path.join(OUT, f'bible_{stamp}.txt')
    img = make_image(title, lines, url, date_str)
    img.save(img_path)
    with open(txt_path, 'w', encoding='utf-8') as f:
        f.write('URL: ' + url + '\nTITLE: ' + title + '\n\n' + '\n'.join(lines))
    return img_path, txt_path


def parse_target_date():
    args = sys.argv[1:]
    for i, arg in enumerate(args):
        if arg == '--date' and i + 1 < len(args):
            return datetime.datetime.strptime(args[i + 1], '%Y-%m-%d').date()
        if arg.startswith('--date='):
            return datetime.datetime.strptime(arg.split('=', 1)[1], '%Y-%m-%d').date()
    # 默认在当天晚上运行，生成第二天的读经图片。
    return datetime.date.today() + datetime.timedelta(days=1)


def main():
    target_date = parse_target_date()
    date_str = target_date.strftime('%Y年%m月%d日')
    title = '生命读经 · ' + date_str
    if not any(arg.startswith('--date') for arg in sys.argv[1:]):
        log(f'未指定 --date，默认生成明天内容: {date_str}')
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        pid = sys.argv[1]
        link_text = ''
        url = BASE + 'profile.aspx?pid=' + pid
        log(f'使用指定 pid={pid}')
    else:
        pid, link_text, href = find_today_pid(target_date)
        url = href if href.startswith('http') else BASE + href.lstrip('/')
        log(f'找到目标日期链接: date={date_str} pid={pid} text={link_text} url={url}')

    html = fetch(url)
    soup = BeautifulSoup(html, 'lxml')
    lines = clean_text(soup)
    if lines and re.fullmatch(r'\d{1,2}月\d{1,2}日', lines[0]):
        lines = lines[1:]
    if len(''.join(lines)) < 300:
        raise RuntimeError(f'正文过短，疑似抓到导航页：{len("".join(lines))} 字')
    img_path, txt_path = save_outputs(lines, url, title, date_str)
    log(f'图片已生成: {img_path}')
    log(f'文本已保存: {txt_path}')
    log(f'LINES={len(lines)} CHARS={sum(len(x) for x in lines)}')
    print(img_path)
    return img_path


if __name__ == '__main__':
    try:
        main()
    except Exception:
        log('FAILED\n' + traceback.format_exc())
        raise
