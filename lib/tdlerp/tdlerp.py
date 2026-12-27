"""
tdlerp - OP のパラメータを、今の値から目標値へ時間をかけて補間 / 切り替える Python モジュール (Lag CHOP の代わり)

Text DAT「tdlerp」の File にこのファイルを指定して使う。
  mod.tdlerp.Tween(...)               (local/modules に置いた場合。README 参照)
  op('<パス>/tdlerp').module.Tween(...)

主な使い方: CHOP Execute DAT などのイベントで 1 回呼ぶだけ。あとはモジュールが毎フレーム par.val を書き換える
  def onOffToOn(channel, sampleIndex, val, prev):
      mod.tdlerp.TweenPar(op('transform1'), 'bgcolor', (1, 0.2, 0.2, 1), time=0.5)
      mod.tdlerp.TweenPar(op('level1'), 'invert', val, 0.5, 'expo_out')     # val (float) が一番簡単。channel をそのまま渡しても可

関数
  Tween(pars, values, time, ease, delay)
      Par (または Par のリスト) を、今の値から values へ time 秒で補間する
      values: 1 つの値 (数値 / bool / 文字列 / Channel / Par。全部に同じ値) か、Par と同じ個数の並び
              (list / tuple / ParGroup。要素は上と同じ)。Channel / Par は呼んだ時点の値 (eval) になる
  TweenPar(o, name, values, time, ease, delay)
      OP と名前で指定する。name が 1 つのパラメータならそれを、無ければ
      name + r g b a / x y z w / u v w / 1 2 3 4 の順に探して values の個数だけ使う
      例: TweenPar(op('transform1'), 'bgcolor', (0, 0, 0, 1))   -> bgcolorr, bgcolorg, bgcolorb, bgcolora
  Stop(pars=None, finish=False)
      補間をやめる (None なら全部)。finish=True なら目標値にしてから止める
  IsTweening(par)
  Smooth / Follow   パラメータの式の中で使う版 (毎フレーム評価される式向け)
  Lerp(a, b, t) / Ease(name, x)

- パラメータの種類で動きが変わる
    Float 系 (RGB / XYZ など含む) : 補間。Int : 補間して四捨五入して書き込む
    Toggle / Momentary : 補間せず、delay + time 経過後に切り替える (数値 0.5 以上 / 'on' 'true' '1' が True)
    Menu / StrMenu : 同じく終わりに切り替える (文字列はそのまま、数値は menuNames の番号)
    Str / File / OP など : 同じく終わりに値を入れる。Pulse : 終わりに pulse() する (値は無視)
- 同じパラメータに新しく Tween すると、前の補間を止めて「今の値」から始める (途中で切り替えても飛ばない)
- 式 (Expression) や Export が入ったパラメータは、定数 (Constant) に切り替えてから書き換える
- 時間は absTime.seconds 基準。毎フレームの更新は TDResources 基準の run() なので、
  タイムラインを一時停止していても進む
"""

import math

# ----------------------------------------------------------------------
# イージング (x: 0〜1 -> 0〜1)
# ----------------------------------------------------------------------
EASES = {
	'linear':     lambda x: x,
	'smooth':     lambda x: x * x * (3 - 2 * x),                       # smoothstep
	'smoother':   lambda x: x * x * x * (x * (6 * x - 15) + 10),       # smootherstep
	'in':         lambda x: x * x * x,                                  # cubic in
	'out':        lambda x: 1 - (1 - x) ** 3,                           # cubic out
	'inout':      lambda x: 4 * x * x * x if x < 0.5 else 1 - (-2 * x + 2) ** 3 / 2,
	'expo_out':   lambda x: 1.0 if x >= 1 else 1 - 2 ** (-10 * x),
	'sine_inout': lambda x: -(math.cos(math.pi * x) - 1) / 2,
}


def Ease(name, x):
	x = 0.0 if x < 0 else 1.0 if x > 1 else x
	f = EASES.get(name)
	if f is None:
		raise ValueError('[tdlerp] unknown ease %r (%s)' % (name, ', '.join(EASES)))
	return f(x)


def Lerp(a, b, t):
	return a + (b - a) * t


def _now():
	return absTime.seconds


def _num(v):
	return float(v.eval()) if hasattr(v, 'eval') else float(v)   # Channel / Par も受け付ける


# ----------------------------------------------------------------------
# パラメータの補間 (イベントで 1 回呼ぶ)
# ----------------------------------------------------------------------
_tweens = {}            # key -> [par, start, target, t0, dur, ease, kind]
_scheduled = [False]
SUFFIXES = ('rgba', 'xyzw', 'uvw', '1234')

# 対象パラメータの種類 (kind)
#   float / int : 補間する (int は書き込むとき四捨五入)
#   bool / menu / set / pulse : 補間せず、time 経過後 (終わりの時刻) に 1 回だけ切り替える
_NUM_KINDS = ('float', 'int')
_STYLE_KINDS = {
	'float': 'float', 'rgb': 'float', 'rgba': 'float', 'xy': 'float', 'xyz': 'float', 'xyzw': 'float',
	'uv': 'float', 'uvw': 'float', 'wh': 'float',
	'int': 'int',
	'toggle': 'bool', 'momentary': 'bool',
	'menu': 'menu', 'strmenu': 'menu',
	'pulse': 'pulse',
}


def _flag(par, name):
	try:
		return bool(getattr(par, name, False))
	except Exception:
		return False


def _kind(par):
	"""par の種類。style 名で決め、分からなければ isXxx 属性で決める"""
	try:
		style = str(getattr(par, 'style', '') or '').lower()
	except Exception:
		style = ''
	k = _STYLE_KINDS.get(style)
	if k:
		return k
	for attr, kind in (('isPulse', 'pulse'), ('isToggle', 'bool'), ('isMenu', 'menu'),
					   ('isString', 'set'), ('isInt', 'int'), ('isFloat', 'float')):
		if _flag(par, attr):
			return kind
	# 表にも属性にも無いスタイルでも、値が数値なら補間する (bool は除く)
	try:
		v = par.eval()
		if isinstance(v, (int, float)) and not isinstance(v, bool):
			return 'float'
	except Exception:
		pass
	return 'set'                        # Str / File / OP / COMP / その他


def _parKey(par):
	return '%s:%s' % (par.owner.path, par.name)


def _parList(pars):
	if hasattr(pars, 'eval') and hasattr(pars, 'owner') and not hasattr(pars, '__iter__'):   # Par 1 つ
		return [pars]
	return list(pars)                                          # Par のリスト (ParGroup も可)


def _isSeq(v):
	"""値の並び (list / tuple / ParGroup など) なら True。数値・文字列・Channel・Par・numpy スカラーは 1 つの値"""
	if isinstance(v, (list, tuple)):
		return True
	if isinstance(v, (str, bytes)) or not hasattr(v, '__iter__'):
		return False
	try:
		iter(v)
	except TypeError:
		return False
	return True


def _values(values):
	"""(値のリスト, 1 つの値か) を返す。1 つの値なら [values]"""
	if _isSeq(values):
		return list(values), False
	return [values], True


def _count(values):
	return len(_values(values)[0])


def _resolve(v):
	return v.eval() if hasattr(v, 'eval') else v               # Channel / Par はその時点の値にする


def _toBool(v):
	v = _resolve(v)
	if isinstance(v, str):
		return v.strip().lower() in ('on', 'true', '1', 'yes')
	return float(v) >= 0.5


def _target(par, kind, v):
	"""目標値を kind に合わせた形にする (float / int は float、他は書き込む値そのもの)"""
	v = _resolve(v)
	if kind in _NUM_KINDS:
		return float(v)                 # bool も可 (True -> 1.0)
	if kind == 'bool':
		return _toBool(v)
	if kind == 'menu':
		if isinstance(v, str):
			return v
		i = int(round(float(v)))
		names = getattr(par, 'menuNames', None)
		try:
			if names is not None and 0 <= i < len(names):
				return names[i]
		except Exception:
			pass
		return str(i)
	if kind == 'pulse':
		return None                     # 値は使わない
	return v


def Tween(pars, values, time=0.3, ease='smooth', delay=0.0):
	"""pars を今の値から values へ time 秒で補間する。
	   pars  : Par、または Par のリスト
	   values: 1 つの値 (数値 / bool / 文字列 / Channel / Par。全部に同じ値) か、
	           pars と同じ個数の並び (list / tuple / ParGroup。要素は上と同じ)。Channel / Par はその場の値で確定
	   delay : 始めるまでの秒数
	   Float 系は補間、Int は補間して四捨五入、Toggle / Menu / Str など補間できないものは
	   delay + time 経過後に切り替える (Pulse はそのとき pulse する)"""
	Ease(ease, 0)                       # ease 名の確認 (登録する前に)
	pars = _parList(pars)
	values, single = _values(values)
	if single:
		values = values * len(pars)
	if len(values) != len(pars):
		raise ValueError('[tdlerp] pars (%d) and values (%d) differ in count' % (len(pars), len(values)))
	now = _now()
	new = []
	for p, v in zip(pars, values):      # 先に全部変換する (途中で失敗しても何も登録しない)
		kind = _kind(p)
		new.append((p, kind, _target(p, kind, v)))
	for p, kind, target in new:
		if p.mode != ParMode.CONSTANT:
			if kind != 'pulse':
				p.val = p.eval()        # 今の値のまま定数に切り替える
			p.mode = ParMode.CONSTANT
		k = _parKey(p)
		start = None
		if kind in _NUM_KINDS:
			old = _tweens.get(k)
			start = _valueAt(old, now) if old is not None and old[6] in _NUM_KINDS else float(p.eval())   # 補間中なら今の時刻の値から
		_tweens[k] = [p, start, target, now + max(delay, 0.0), max(time, 0.0), ease, kind]
	_update()


def TweenPar(o, name, values, time=0.3, ease='smooth', delay=0.0):
	"""OP o のパラメータ name (または name + r/g/b/a など) を補間する"""
	if o is None:
		raise ValueError('[tdlerp] OP not found')
	p = getattr(o.par, name, None)
	if p is not None:
		return Tween(p, values, time, ease, delay)
	n = _count(values)
	for suf in SUFFIXES:
		pars = [getattr(o.par, name + c, None) for c in suf[:n]]
		if len(pars) == n and all(x is not None for x in pars):
			return Tween(pars, values, time, ease, delay)
	raise ValueError('[tdlerp] %s has no parameter %r (%s)'
					 % (o.path, name, ' / '.join(name + s[:n] for s in SUFFIXES)))


def Stop(pars=None, finish=False):
	"""補間をやめる。pars=None なら全部。finish=True なら目標値にしてから止める (切り替え待ちのものも今すぐ切り替える)"""
	keys = list(_tweens) if pars is None else [_parKey(p) for p in _parList(pars)]
	for k in keys:
		t = _tweens.pop(k, None)
		if t is not None and finish:
			_set(t[0], t[2], t[6])


def IsTweening(par):
	return _parKey(par) in _tweens


def _set(par, v, kind='float'):
	try:
		if par.valid:
			if kind == 'pulse':
				par.pulse()
			elif kind == 'int':
				par.val = int(round(v))
			else:
				par.val = v
			return True
	except Exception:
		pass
	return False


def _progress(t, now):
	p, start, target, t0, dur, ease, kind = t
	return 1.0 if dur <= 0 else (now - t0) / dur


def _valueAt(t, now):
	"""float / int の補間値 (step 系では使わない)"""
	p, start, target, t0, dur, ease, kind = t
	x = _progress(t, now)
	if x <= 0:
		return start
	return target if x >= 1 else Lerp(start, target, Ease(ease, x))


def _update():
	"""補間中のパラメータを今の時刻の値に書き換える"""
	now = _now()
	for k, t in list(_tweens.items()):
		if now < t[3]:
			continue                    # delay 中
		done = _progress(t, now) >= 1
		if t[6] in _NUM_KINDS:
			if not _set(t[0], _valueAt(t, now), t[6]) or done:
				_tweens.pop(k, None)    # 終わった (または OP が消えた)
		elif done:
			_set(t[0], t[2], t[6])      # 切り替え系は終わりの時刻に 1 回だけ
			_tweens.pop(k, None)
	_schedule()


def _tick():
	"""run() で毎フレーム呼ばれる"""
	_scheduled[0] = False
	_update()


def _schedule():
	"""補間が残っていれば、次のフレームの _tick を 1 つだけ予約する"""
	if _tweens and not _scheduled[0]:
		_scheduled[0] = True
		ref = getattr(op, 'TDResources', None)
		if ref is not None:
			run('args[0]()', _tick, delayFrames=1, delayRef=ref)
		else:
			run('args[0]()', _tick, delayFrames=1)


# ----------------------------------------------------------------------
# 式の中で使う版 (毎フレーム評価されるパラメータの式向け)
#   key: 状態を区別する名前。式ごとに別の名前にする (例: me.path + ':scale')
# ----------------------------------------------------------------------
class _State:
	__slots__ = ('start', 'target', 't0', 'dur', 'ease', 'value', 'last')

	def __init__(self, value, now):
		self.start = self.target = self.value = value
		self.t0 = self.last = now
		self.dur = 0.0
		self.ease = 'linear'

	def at(self, now):
		if self.dur <= 0 or now >= self.t0 + self.dur:
			return self.target
		return Lerp(self.start, self.target, Ease(self.ease, (now - self.t0) / self.dur))


_states = {}


def Smooth(key, target, up=0.25, down=None, ease='smooth', byDistance=True):
	"""target が変わるたびに、今の値から target へ up 秒 (下がるときは down 秒) で補間した値を返す。
	   byDistance: True なら時間を残りの距離に比例させる (0〜1 の値向け)"""
	now = _now()
	target = _num(target)
	s = _states.get(key)
	if s is None:
		_states[key] = _State(target, now)
		return target
	if target != s.target:
		cur = s.at(now)
		d = up if target > cur or down is None else down
		if byDistance:
			d *= min(abs(target - cur), 1.0)
		s.start, s.target, s.t0, s.dur, s.ease = cur, target, now, max(d, 0.0), ease
	s.value = s.at(now)
	return s.value


def Follow(key, target, tau=0.2):
	"""指数的に target へ近づく: v += (target - v) * (1 - exp(-dt / tau))"""
	now = _now()
	target = _num(target)
	s = _states.get(key)
	if s is None:
		_states[key] = _State(target, now)
		return target
	if now != s.last:
		a = 1.0 if tau <= 0 else 1.0 - math.exp(-(now - s.last) / tau)
		s.value += (target - s.value) * a
		if abs(target - s.value) < 1e-6:
			s.value = target
		s.last = now
	return s.value
