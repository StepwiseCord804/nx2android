# The guest's x18 in regions (patch_nso.py, DM_TARGET=android). The machine's x18 is not the guest's (bionic keeps its shadow call stack there), so the guest's lives in a
# thread slot. A stub for every single instruction that names it runs about 13 instructions and two jumps for one, and compilers hand x18 out before the callee-saved registers:
# it turns up in the loops that need the most registers (decompressors, codecs, hashes, matrix code). zstd's decoder built for the Switch's CPU ran 1.97 times the instructions.
#
# A region is a copy, in the patch area, of the code between x18 instructions, with x18 replaced by a register S the copied code does not name. The slot is read once on the way in and
# written once on the way out:
#   entry, one for every x18 instruction (its original place becomes a b here):   save S below sp; S = slot; go to the instruction's copy
#   copy:                                                                          the same instructions, x18 → S; branches between them stay inside
#   exit, for every way out:                                                       slot = S (when x18 may have been written since the entry); restore S; b to the original target
# Nothing has to be known about the code around it, so a jump table or a call the rewriter does not know cannot break it: control comes in only at an x18 instruction, where the
# single stub stood, and the original code, still in place, serves every other way to the same instructions. What the copy needs is checked on each instruction: it runs the same at another
# address (adr / adrp are made again), it is no call, exclusive access, system register access or trap, and it leaves sp alone (S is saved at [sp, #-16], as the single stubs
# save theirs; the host's signal handlers run on their own stack, and hle_thread.c on_pause_sig reports those bytes to a garbage collector with every register). Everything else ends the
# copy: control goes back to the original place. The regions are made last, from the final image, so a gate, a spin wait or a frame step put into the code is such an end as well.
# Control enters at most once per x18 instruction it runs, so a region never costs more than the single stubs did.
import bisect, re
from nso_asm import *

POOL = tuple(range(9, 18)) + tuple(range(0, 9)) + tuple(range(19, 29))   # what S may be; x29 (frame chain), x30 and x18 never
GAP, MAX_WORDS = 64, 7000    # a longer run without x18 is not worth a copy; a region's instructions with its ways in and out (tbz reaches 32 KB)
R18, REG = re.compile(r'\b[xw]18\b'), re.compile(r'\b[xw](\d+)\b')
def sext(v, n): return (v ^ 1 << n - 1) - (1 << n - 1)

def branch(w, a):
    """(target, falls through) of a direct branch that is no call, or None"""
    t = w >> 24
    if t & 0xFC == 0x14: return a + 4 * sext(w & 0x3FFFFFF, 26), False
    if t == 0x54 and not w & 0x10 or t & 0x7E == 0x34: return a + 4 * sext(w >> 5 & 0x7FFFF, 19), True
    if t & 0x7E == 0x36: return a + 4 * sext(w >> 5 & 0x3FFF, 14), True
    return None

def rebranch(w, frm, to):
    off = to - frm; t = w >> 24
    if t & 0xFC == 0x14: return B(frm, to)
    n = 14 if t & 0x7E == 0x36 else 19
    assert off % 4 == 0 and -(1 << n + 1) <= off < 1 << n + 1, f'x18 region branch out of range {frm:#x}'
    return w & ~((1 << n) - 1 << 5) | (off >> 2 & (1 << n) - 1) << 5

def kind(w, op):
    """'ok': a copy at another address does the same; 'pc': adr / adrp; 'br': a direct branch; None: the copy ends before it. op = the operand text"""
    if op.startswith(('sp', 'wsp')) or '[sp, #-' in op or '[sp' in op and ('!' in op or '], ' in op): return None   # writes sp, or works below it
    if branch(w, 0): return 'br'
    g = w >> 25 & 15
    if g in (8, 9): return 'pc' if w & 0x1F000000 == 0x10000000 else 'ok'
    if g in (5, 13, 7, 15): return 'ok'
    if g in (4, 6, 12, 14):
        if w & 0x3B000000 == 0x18000000: return None                                      # a literal load
        if w & 0x3F000000 == 0x08000000: return 'ok' if w & 0x3FBFFC00 == 0x089FFC00 else None   # exclusives and cas end it; ldar / stlr do not
        return 'ok'
    return 'ok' if w == NOP or w & 0xFFFFF01F == 0xD503301F and w >> 5 & 7 in (4, 5, 6) else None   # nop; dsb, dmb, isb

def plain_dp(w): return w >> 25 & 15 in (8, 9, 5, 13)
def writes18(w):
    """False only when the encoding rules it out: data processing whose Rd is another register, and a load or store of one register at [xN, #imm] or [xN, xM] that is a store or loads another"""
    if plain_dp(w): return w & 31 == 18
    if w & 0x3B000000 == 0x39000000 or w & 0x3B200C00 == 0x38200800: return w & 31 == 18 and not w & 0x04000000 and w & 0x00C00000 != 0
    return not branch(w, 0)
def fresh18(w):
    """The instruction gives x18 a value without reading it, so the slot need not be read before it. True only for forms known to be so"""
    if w & 31 != 18: return False
    n, m, ra = w >> 5 & 31, w >> 16 & 31, w >> 10 & 31
    if w & 0x1F000000 == 0x10000000: return True                                          # adr, adrp
    if w & 0x1F800000 == 0x12800000: return w >> 29 & 3 in (0, 2)                         # movn, movz (movk keeps the rest)
    if w & 0x1F000000 == 0x11000000 or w & 0x1F800000 == 0x12000000: return n != 18       # add / sub, logical (immediate)
    if w & 0x1F800000 == 0x13000000: return n != 18 and w >> 29 & 3 in (0, 2)             # sbfm, ubfm (bfm keeps the rest)
    if w & 0x1E000000 == 0x0A000000: return n != 18 and m != 18                           # logical, add / sub (register)
    if w & 0x1F000000 == 0x1B000000: return 18 not in (n, m, ra)                          # madd and its family
    if w & 0x1FE00000 == 0x1A800000: return n != 18 and m != 18                           # csel and its family
    if w & 0x3F000000 == 0x39000000: return n != 18 and w & 0x00C00000 != 0 and w >> 22 != 0x3E6   # a load at [xN, #imm] (not prfm)
    if w & 0x3F200C00 == 0x38200800: return n != 18 and m != 18 and w & 0x00C00000 != 0 and w >> 22 != 0x3E2   # a load at [xN, xM]
    return False

class Node:
    """A straight run of copyable instructions: one x18 instruction, or a run without any. succ: the addresses control goes to after it"""
    __slots__ = ('a', 'ins', 'site', 'mask', 'succ', 'w', 'pred')

def graph(insl, sites, hold):
    """The nodes of a function by address. insl: [(address, word, operand text)]; hold: addresses whose words the loader may change (registered cuts)"""
    at = {i[0] for i in insl}; heads, loops = set(), []
    for a, w, _ in insl:
        if br := branch(w, a):
            heads.add(br[0]); heads.add(a + 4)
            if br[0] <= a and br[0] in at: loops.append((br[0], a))
    nodes, cur = {}, None
    for a, w, op in insl:
        s = a in sites; k = None if a in hold and not s else kind(w, op)
        if k is None: cur = None; continue
        if cur is None or s or cur.site or a in heads or cur.succ != [a]:
            cur = Node(); cur.a, cur.ins, cur.site, cur.mask, cur.pred = a, [], s, 0, []; nodes[a] = cur
        cur.ins.append((a, w, op, k)); br = branch(w, a) if k == 'br' else None
        cur.succ = [a + 4] if not br else [br[0], a + 4] if br[1] else [br[0]]
        for r in REG.findall(op): cur.mask |= 1 << int(r)
    # how often a run executes, guessed from the loops (backward branches) around it
    tops = sorted(lo for lo, _ in set(loops)); ends = sorted(hi for _, hi in set(loops))
    for n in nodes.values():
        n.w = 8 ** min(bisect.bisect_right(tops, n.a) - bisect.bisect_left(ends, n.a), 5)
        for s in n.succ:
            if s in nodes: nodes[s].pred.append(n.a)
    return nodes

def reach(nodes, start, ok, back):
    seen, todo = set(), [a for a in start if ok(nodes[a])]
    while todo:
        a = todo.pop()
        if a in seen: continue
        seen.add(a); n = nodes[a]
        todo += [s for s in (n.pred if back else n.succ) if s not in seen and s in nodes and ok(nodes[s])]
    return seen

def parts(nodes, keep):
    """The connected parts of a set of nodes"""
    left = set(keep)
    while left:
        part, todo = set(), [left.pop()]
        while todo:
            a = todo.pop(); part.add(a)
            for s in nodes[a].succ + nodes[a].pred:
                if s in left: left.discard(s); todo.append(s)
        yield part

def between(nodes, entries, ok):
    """What lies on a way from one of the entries to an x18 instruction, itself included"""
    f = reach(nodes, entries, ok, False)
    return f & reach(nodes, [a for a in f if nodes[a].site], lambda n: n.a in f, True)

def plan(nodes):
    """[(S, the nodes of a region, the x18 instructions that enter it)]: each x18 instruction enters one region; a region may hold copies of others too"""
    words = lambda a, p: sum(1 + (i[3] == 'pc') for i in nodes[a].ins) + 6 * nodes[a].site + sum(7 for t in nodes[a].succ if t not in p) + 1
    fits = lambda p: sum(words(a, p) for a in p) <= MAX_WORDS
    def free(p):
        m = 0
        for a in p: m |= nodes[a].mask
        return next((r for r in POOL if not m >> r & 1), None)
    out, left = [], {a for a, n in nodes.items() if n.site}
    short = lambda n: n.site or len(n.ins) <= GAP
    for part in parts(nodes, between(nodes, left, short)):
        mine = left & part; s = free(part)
        if s is not None and fits(part): out.append((s, part, mine)); continue
        while mine:   # no register is free in all of it: the best regions some register allows, by the jumps in and out they save
            cand = []
            for s in POOL:
                ok = lambda n: n.a in part and not n.mask >> s & 1
                for p in parts(nodes, between(nodes, mine, ok)):
                    e = mine & p; exits = sum(min(nodes[a].w, nodes[t].w if t in nodes else 1) / len(nodes[a].succ) for a in p for t in nodes[a].succ if t not in p)
                    gain = sum(nodes[a].w for a in e) - exits
                    if len(e) > 1 and gain > 0 and fits(p): cand.append((-gain, min(p), s, p, e))
            took = False
            for _, _, s, p, e in sorted(cand, key=lambda c: c[:3]):
                if e <= mine: out.append((s, p, e)); mine -= e; took = True
            if not took: break
        out += [(free({a}), {a}, {a}) for a in sorted(mine)]
    return sorted(out, key=lambda r: min(r[2]))

def emit_region(nodes, s, part, entries, subst, here, emit, patch, base, put_branch, slot):
    """One region at the end of the patch area. patch, base: the patch area's bytes and its offset, for the branches filled in once their targets have a place.
    → [(copy, original, instructions)], to read an address in a copy as the game's"""
    order, copy, fixes, runs = sorted(part), {}, [], []
    # x18 may differ from the slot on arrival at a node: written on some way from an entry
    dirty, todo = set(), []
    wr = {a: nodes[a].site and writes18(nodes[a].ins[0][1]) for a in order}
    for a in order:
        if wr[a]: todo += nodes[a].succ
    while todo:
        t = todo.pop()
        if t in part and t not in dirty: dirty.add(t); todo += nodes[t].succ
    def way_out(t, d):
        if d:
            x = 16 if s != 16 else 17
            emit(STUR(x, 31, -24)); emit(MRS_TPIDR(x)); emit(LDRX(x, x, 2)); emit(STRX(s, x, slot // 8)); emit(LDP(x, s, 31, -24))
        else: emit(LDUR(s, 31, -16))
        emit(B(here(), t))
    def way_in(a, falls):
        put_branch(a, here()); emit(STUR(s, 31, -16))
        if not fresh18(nodes[a].ins[0][1]): emit(MRS_TPIDR(s)); emit(LDRX(s, s, 2)); emit(LDRX(s, s, slot // 8))
        if not falls: fixes.append((len(patch), 0x14000000, a)); emit(0)
    first = order[0] if order[0] in entries else None
    for a in sorted(entries - {first}): way_in(a, False)
    if first is not None: way_in(first, True)
    for i, a in enumerate(order):
        n = nodes[a]; copy[a] = here(); d = a in dirty or wr[a]
        for at, w, op, k in n.ins:
            if runs and (here(), at) == (runs[-1][0] + 4 * runs[-1][2], runs[-1][1] + 4 * runs[-1][2]): runs[-1][2] += 1
            else: runs.append([here(), at, 1])
            if k == 'br':
                t = branch(w, at)[0]; w = w & ~31 | s if R18.search(op) else w
                if t in part: fixes.append((len(patch), w, t))
                elif not branch(w, at)[1]: way_out(t, d); continue
                else: fixes.append((len(patch), w, (t, d)))
                emit(0)
            elif k == 'pc':
                rd = s if w & 31 == 18 else w & 31; imm = sext((w >> 5 & 0x7FFFF) << 2 | w >> 29 & 3, 21); t = (at & ~0xFFF) + (imm << 12) if w >> 31 else at + imm
                emit(ADRP(rd, here(), t))
                if not w >> 31: emit(ADDI(rd, rd, t & 0xFFF))
            else: emit(subst(at, w, s) if R18.search(op) else w)
        if n.succ[-1] == n.ins[-1][0] + 4 and (n.ins[-1][3] != 'br' or len(n.succ) == 2):   # falls through
            t = n.succ[-1]
            if t not in part: way_out(t, d)
            elif order[i + 1] != t: fixes.append((len(patch), 0x14000000, t)); emit(0)
    outs = {}
    for _, _, t in fixes:
        if isinstance(t, tuple) and t not in outs: outs[t] = here(); way_out(*t)
    for i, w, t in fixes: patch[i:i + 4] = rebranch(w, base + i, outs[t] if isinstance(t, tuple) else copy[t]).to_bytes(4, 'little')
    return runs
