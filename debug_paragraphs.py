import requests, re
from bs4 import BeautifulSoup

url = 'http://caipu360.vip/profile.aspx?pid=1249'
headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36'}
r = requests.get(url, headers=headers, timeout=25)
r.encoding = r.apparent_encoding or 'utf-8'
soup = BeautifulSoup(r.text, 'lxml')

target = '我们只需要藉着将心思置于灵'
node = soup.find(string=re.compile(target))
print('NODE:', repr(node))
cur = node.parent
for i in range(8):
    if cur is None:
        break
    print('\nLEVEL', i, 'TAG', cur.name, 'ID=', cur.get('id'), 'CLASS=', cur.get('class'))
    print('TEXT:', cur.get_text(' ', strip=True)[:1800])
    print('HTML:', str(cur)[:2500])
    cur = cur.parent

# 找包含目标文本的最近块级标签
block = node
while block is not None and block.name not in {'p', 'div', 'td', 'section', 'article'}:
    block = block.parent
print('\nNEAREST BLOCK:', block.name if block else None, block.get('id') if block else None, block.get('class') if block else None)
if block:
    print('BLOCK HTML:\n', str(block)[:6000])
    print('\nBLOCK PARENT CHILDREN:')
    parent = block.parent
    for idx, child in enumerate(parent.children):
        if getattr(child, 'get_text', None):
            txt = child.get_text(' ', strip=True)
            if txt:
                print(idx, child.name, child.get('id'), child.get('class'), repr(txt[:300]))
