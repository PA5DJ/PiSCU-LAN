import re

TOK = re.compile(r'\s*(\(|\)|"(?:\\.|[^"\\])*"|[^\s()"]+)')

def parse(text):
    stack = [[]]
    pos = 0
    n = len(text)
    while pos < n:
        m = TOK.match(text, pos)
        if not m:
            break
        t = m.group(1)
        pos = m.end()
        if t == '(':
            stack.append([])
        elif t == ')':
            x = stack.pop()
            stack[-1].append(x)
        else:
            stack[-1].append(t)
    return stack[0]

def dump(x, ind=0):
    if not isinstance(x, list):
        return x
    if all(not isinstance(e, list) for e in x):
        return '(' + ' '.join(x) + ')'
    out = '(' + ' '.join(e for e in x if not isinstance(e, list) and x.index(e) == 0) if False else None
    parts = []
    head = []
    for e in x:
        if isinstance(e, list):
            parts.append('\n' + '  ' * (ind + 1) + dump(e, ind + 1))
        else:
            if parts:
                parts.append(' ' + e)
            else:
                head.append(e)
    return '(' + ' '.join(head) + ''.join(parts) + ')'

def find(x, key):
    return [e for e in x if isinstance(e, list) and e and e[0] == key]

def first(x, key):
    r = find(x, key)
    return r[0] if r else None

_libcache = {}

def lib_symbol(lib_id, extra_libs=None):
    """Return flattened symbol sexp (list) with name set to full lib_id."""
    lib, name = lib_id.split(':')
    from paths import SYMBOLS
    path = (extra_libs or {}).get(lib, f'{SYMBOLS}{lib}.kicad_sym')
    if path not in _libcache:
        _libcache[path] = parse(open(path, encoding='utf-8').read())[0]
    root = _libcache[path]
    syms = {e[1].strip('"'): e for e in find(root, 'symbol')}
    s = syms[name]
    ext = first(s, 'extends')
    import copy
    if ext:
        parent = copy.deepcopy(syms[ext[1].strip('"')])
        pname = ext[1].strip('"')
        # override properties
        props = {p[1]: p for p in find(s, 'property')}
        newp = []
        for e in parent:
            if isinstance(e, list) and e[0] == 'property' and e[1] in props:
                newp.append(props[e[1]])
            elif isinstance(e, list) and e[0] == 'symbol':
                e = copy.deepcopy(e)
                e[1] = e[1].replace(pname, name)
                newp.append(e)
            else:
                newp.append(e)
        # properties only the child has, before the units
        have = {e[1] for e in newp if isinstance(e, list) and e[0] == 'property'}
        extra = [p for k, p in props.items() if k not in have]
        at = next(i for i, e in enumerate(newp) if isinstance(e, list) and e[0] == 'symbol')
        s = newp[:at] + extra + newp[at:]
        s[1] = '"' + name + '"'
    s = copy.deepcopy(s)
    s[1] = '"' + lib_id + '"'
    return s

def pins(sym):
    """list of (number, x, y, angle, name, hidden) incl. sub units (unit 0/1 only)."""
    res = []
    for sub in find(sym, 'symbol'):
        for p in find(sub, 'pin'):
            at = first(p, 'at')
            num = first(p, 'number')[1].strip('"')
            nm = first(p, 'name')[1].strip('"')
            hidden = 'hide' in p
            res.append((num, float(at[1]), float(at[2]), float(at[3]), nm, hidden))
    return res
