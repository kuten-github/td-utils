"""
camrig_setup - camera_rig_3d / camera_rig_2d のセットアップ (td-utils/lib/camrig)

各モジュールの setup_pars (Text DAT) が次のように呼ぶ。何度実行してもよい (まだ無いものだけを作る)。
  op('camrig_setup').module.Setup(me.parent(), '3d', 'CameraRig3dExt', rebuild=False)

  rebuild = False : まだ無いパラメータだけを追加する (既存のパラメータと値はそのまま)
  rebuild = True  : このスクリプトのページを作り直す (値はリセットされる)

前提: 同じ COMP の中に Text DAT「camrig_core」(File = camrig_core.py) と、拡張の Text DAT (名前 = extName) がある。
カメラ (cam<T>_<n> / cam_out_<T>) は、このスクリプトではなく拡張が作る。

作るもの
  1) ページ  Cameras : Sequence「Cam」(1 ブロック = カメラ 1 台)
			 Groups  : Sequence「Grp」(1 ブロック = グループ 1 つ。初期は Group1 / Group2 / Group3 / Group4)
			 Switch  : Swgroup / Sworder / Swupdate / Swindex / Swblendtime / Swblendease
			 Impact  : Impact (Pulse) / Imp*
			 Effects : Fxfov / Fxshake / Fxshakespeed / Fxshakeamount / Fxdof / Fxaperture / Dofquality / Dofmaxradius (3D。全カメラ共通)
			 Render  : Rendergeo / Renderlights (3D) / Resolution / Bgcolor
			 Control : Rebuildcams / Checkrotation (3D) / Rotreset (Rotation Strength + Impact Spin) / Rotresettime / Rotresetease
			 Preset  : Jsonfile / Jsonexport / Jsonimport / Jsonmerge
	 Sequence の作り方は公式ドキュメントどおり (appendSequence -> ブロック内のパラメータを素の名前で追加 ->
	 seq.blockSize -> seq.numBlocks)。ブロックのパラメータ名は Cam0name / Grp1label ... (添字のあとは小文字)
  2) 内部のオペレーター: clock / cams / outs / state (+ *_callbacks) / rig_state / プレビュー / レンダー / out1 (TOP) / out2 (CHOP)
  3) 変更の検出: parexec / cam_pars + cam_pars_exec / grp_pars + grp_pars_exec
"""

import re
import traceback

SETUP_VERSION = 1
INITIAL_GROUPS = ('Group1', 'Group2', 'Group3', 'Group4')
INITIAL_CAM = {
	'3d': {'name': 'cam3d_1', 'group': 'Group1', 'motion': '3d_orbit', 'distance': 10.0},
	'2d': {'name': 'cam2d_1', 'group': 'Group1', 'motion': '2d_float', 'distance': 2.0},
}
CAM_BLOCK_SIZE = {'3d': 26, '2d': 18}    # Cam の 1 ブロックのパラメータ組 (ParGroup) の数 (見出しも 1 組)
STATIC_POS = (0.0, 2.5, 10.0)             # Static の Position の初期値 (前の Static の基準の位置に近い)
SWAP_MENU_SOURCE = "tdu.TableMenu(me.op('swap_menu'), nameCol='name', labelCol='label')"   # Swap A / B の項目
APERTURE_SCALE = 0.01                    # ぼけの強さ = Aperture x DOF x APERTURE_SCALE

# --- パラメータの並び・セクション・ラベル (2026-12-13 の VISTA_SCENE/camera_rig の手直しに合わせる) ---
#   ラベルの {D} は '3D' / '2D'。セクション = True の組の上に区切り線が入る。
#   setup は実行のたびに、既存のパラメータにもラベル・セクション・並び (Cam 以外のページ) を当て直す
def pageNames(D):
	if D == '3D':
		return ('Cameras ' + D, 'Groups', 'Switch', 'Impact', 'Effects', 'Render', 'Control', 'Preset')
	return ('Cameras ' + D, 'Groups', 'Switch', 'Impact', 'Render', 'Control', 'Preset')


CAM_LABEL = {'Cam': 'Cameras {D}', 'Grp': 'Groups {D}'}   # Sequence のヘッダーのラベル
# Cam のブロック: (基本名, ラベル, セクション)。この順に作る
#   共通 (Name ... Rotation Strength) のあとに、モーションごとの見出し (hdr*: Header) とそのモーションのパラメータ。
#   見出しの下はそのモーションのときだけ有効 (camrig_core.MOTION_SECTIONS / CameraRigBase._applyEnable)
CAM_LAYOUT = {
	'3d': (('name', 'Name', False), ('group', 'Group', False), ('motion', 'Motion', False),
		   ('target', 'Target', False), ('lookat', 'Look At', False),
		   ('focusop', 'Focus OP (SOP / POP / Geometry COMP)', False),
		   ('distance', 'Distance', False), ('rotstrength', 'Rotation Strength', False),
		   ('rotoffset', 'Rotation Offset (deg)', False),
		   ('hdrstatic', 'Static', True), ('position', 'Position', False),
		   ('hdrorbit', 'Orbit', True), ('orbitrate', 'Speed (rev/s)', False), ('orbitphase', 'Phase (deg)', False),
		   ('orbitaxis', 'Axis', False), ('axisoffset', 'Axis Offset', False),
		   ('hdrfly', 'Fly-through', True), ('flyrate', 'Speed (cycle/s)', False), ('flyphase', 'Phase (deg)', False),
		   ('flysway', 'Sway', False), ('theta', 'Theta', False), ('phi', 'Phi', False),
		   ('hdrdolly', 'Dolly Zoom', True), ('dollyrate', 'Speed (cycle/s)', False), ('dollyphase', 'Phase (deg)', False),
		   ('dollydepth', 'Depth', False)),
	'2d': (('name', 'Name', False), ('group', 'Group', False), ('motion', 'Motion', False),
		   ('distance', 'Distance', False), ('rotstrength', 'Rotation Strength', False),
		   ('rotoffset', 'Rotation Offset (deg)', False),
		   ('hdrpan', 'Pan', True), ('panrate', 'Speed (cycle/s)', False), ('panphase', 'Phase (deg)', False),
		   ('panamount', 'Amount', False),
		   ('hdrzoom', 'Zoom', True), ('zoomrate', 'Speed (cycle/s)', False), ('zoomphase', 'Phase (deg)', False),
		   ('zoomamount', 'Amount', False),
		   ('hdrfloat', 'Float', True), ('floatrate', 'Speed (cycle/s)', False), ('floatphase', 'Phase (deg)', False),
		   ('floatamount', 'Amount', False)),
}
GRP_LAYOUT = (('label', 'Name', False),)
# Cam 以外のページ: (パラメータ組の名前, ラベル, セクション)。'Header*' は見出し (無ければ作る)。3D / 2D に無いものは飛ばす
PAGE_LAYOUT = {
	'Switch': (('Headerswitch', '{D} Switch Settings', True), ('Swgroup', '{D} Active Group', False),
			   ('Sworder', '{D} Order', False), ('Swupdate', '{D} Update', False), ('Swindex', '{D} Index', False),
			   ('Swblendtime', '{D} Blend Time (s)', False), ('Swblendease', '{D} Blend Ease', False)),
	'Impact': (('Headerimpact', '{D} Impact Settings', True), ('Impact', 'Impact {D}', False),
			   ('Impswitchpeak', 'Switch Peak {D}', False), ('Impspindir', 'Spin Dir {D}', False),
			   ('Impduration', 'Duration {D} (s)', False), ('Impattack', 'Attack {D}', False),
			   ('Impspin', 'Spin {D}', False), ('Impzoom', 'Zoom {D}', False),
			   ('Impattackease', 'Attack Ease {D}', False), ('Impreleaseease', 'Release Ease {D}', False),
			   ('Impspinease', 'Spin Ease {D}', False)),
	'Effects': (('Headerlens', 'Lens (all cameras)', True), ('Fxfov', 'FOV (deg)', False),
				('Headershake', 'Shake (all cameras)', True), ('Fxshake', 'Shake', False),
				('Fxshakespeed', 'Shake Speed', False), ('Fxshakeamount', 'Shake Amount', False),
				('Headerdof', 'DOF (all cameras)', True), ('Fxdof', 'DOF', False), ('Fxaperture', 'Aperture', False),
				('Dofquality', 'DOF Quality (samples)', False), ('Dofmaxradius', 'DOF Max Radius', False)),
	'Render': (('Resolution', 'Resolution', False), ('Bgcolor', 'Background', False),
			   ('Rendergeo', 'Geometry {D} (null = preview)', False), ('Renderlights', 'Lights {D} (paths, space separated)', False)),
	'Control': (('Rebuildcams', 'Rebuild Cameras', False), ('Checkrotation', 'Check Rotation', False),
				('Rotreset', 'Reset Rotation (all cameras + impact spin)', True), ('Rotresettime', 'Reset Rotation Time (s)', False),
				('Rotresetease', 'Reset Rotation Ease', False),
				('Activegroup', 'Active Group', True),
				('Reordera', 'Swap A', False), ('Reorderb', 'Swap B', False),
				('Reorderswap', 'Swap Cameras', False),
				('Reordersort', 'Sort Cameras by Group', True),
				('Reordergroupa', 'Swap Group A', False), ('Reordergroupb', 'Swap Group B', False),
				('Reordergroupswap', 'Swap Groups', False)),
	'Preset': (('Jsonfile', 'JSON File', False), ('Jsonexport', 'Export JSON', False), ('Jsonimport', 'Import JSON', False),
			   ('Jsonmerge', 'Merge JSON (append cameras)', False)),
}
# Sequence (Cam* / Grp*) は parexec で見ない (ブロックを消したとき、消えたパラメータで onValueChange が呼ばれて TD が落ちる)
PAREXEC_PARS = 'Sw* Imp* Json* Reorder* Rotreset Rebuildcams Checkrotation'

CAMS_TEXT = '''"""
Script CHOP「cams」のコールバック (camrig_setup が書き込む。手で直しても次の setup で上書きされる)
  Sequence Cam のブロック 1 つ = 1 サンプル。モーション適用後の値
"""

def onSetupParameters(scriptOp):
	return

def onPulse(par):
	return

def onCook(scriptOp):
	ext = getattr(parent().ext, '@@EXT@@', None)
	if ext is not None:
		ext.CookCams(scriptOp)
	return
'''

OUTS_TEXT = '''"""
Script CHOP「outs」のコールバック (camrig_setup が書き込む)
  1 サンプル。スイッチ / ブレンド / インパクト後の値。cam_out_@@T@@ が読む
"""

def onSetupParameters(scriptOp):
	return

def onPulse(par):
	return

def onCook(scriptOp):
	ext = getattr(parent().ext, '@@EXT@@', None)
	if ext is not None:
		ext.CookOuts(scriptOp)
	return
'''

STATE_TEXT = '''"""
Script CHOP「state」のコールバック (camrig_setup が書き込む)
  out2 に出す状態: @@CHANS@@ (cam / prev は 0 始まり、なしは -1)
"""

def onSetupParameters(scriptOp):
	return

def onPulse(par):
	return

def onCook(scriptOp):
	ext = getattr(parent().ext, '@@EXT@@', None)
	if ext is not None:
		ext.CookState(scriptOp)
	return
'''

PAREXEC_TEXT = '''"""
Parameter Execute DAT「parexec」のコールバック (camrig_setup が書き込む)
  OPs        : ..
  Parameters : @@PARS@@  (Sequence は cam_pars / grp_pars が見る)
"""

def onValueChange(par, prev):
	ext = getattr(parent().ext, '@@EXT@@', None)
	if ext is not None:
		ext.OnParChange(par)
	return

def onPulse(par):
	ext = getattr(parent().ext, '@@EXT@@', None)
	if ext is not None:
		ext.OnPulse(par)
	return

def onExpressionChange(par, val, prev):
	return

def onExportChange(par, val, prev):
	return

def onEnableChange(par, val, prev):
	return

def onModeChange(par, val, prev):
	return
'''

TABLE_EXEC_TEXT = '''_warned = []   # 例外は最初の 1 回だけ表示する

def onTableChange(dat):
	ext = getattr(parent().ext, '@@EXT@@', None)
	if ext is None:
		return
	try:
		ext.@@METHOD@@()
	except Exception as e:
		if not _warned:
			_warned.append(1)
			print('[@@TITLE@@] @@NAME@@: @@METHOD@@ raised (further errors hidden):', repr(e))
	return

def onRowChange(dat, rows):
	return

def onColChange(dat, cols):
	return

def onCellChange(dat, cells, prev):
	return

def onSizeChange(dat):
	return
'''

# 入力 0 = render_3d (色)、入力 1 = depth_3d (カメラ空間の直線距離)
# uFocus = (ピントの距離, ぼけの強さ, 半径の上限 (高さに対する割合), サンプル数)  uClip = (near, far)
DOF_PIXEL_TEXT = '''// camera_rig_3d dof_3d のピクセルシェーダー (camrig_setup が書き込む。手で直しても次の setup で上書きされる)
uniform vec4 uFocus;
uniform vec4 uClip;
out vec4 fragColor;

const int MAX_SAMPLES = 128;
const float GOLDEN_ANGLE = 2.39996323;

float depthAt(vec2 uv)
{
	float d = texture(sTD2DInputs[1], uv).r;
	float far = uClip.y;
	if (d <= 0.0 || d >= far) d = far;
	return d;
}

float cocAt(float d)
{
	return min(uFocus.y * abs(d - uFocus.x) / max(d, 1e-4), uFocus.z);
}

void main()
{
	vec2 uv = vUV.st;
	vec4 c0 = texture(sTD2DInputs[0], uv);
	float strength = uFocus.y;
	float maxR = uFocus.z;
	if (strength <= 0.0 || maxR <= 0.0) {
		fragColor = TDOutputSwizzle(c0);
		return;
	}
	vec2 res = uTD2DInfos[0].res.zw;
	float aspect = res.x / res.y;
	int n = clamp(int(uFocus.w), 1, MAX_SAMPLES);

	vec4 sum = c0;
	float wsum = 1.0;
	for (int i = 0; i < MAX_SAMPLES; i++) {
		if (i >= n) break;
		float r = sqrt((float(i) + 0.5) / float(n)) * maxR;
		float th = float(i) * GOLDEN_ANGLE;
		vec2 off = vec2(cos(th), sin(th)) * r;
		off.x /= aspect;
		vec2 suv = uv + off;
		float coc = cocAt(depthAt(suv));
		if (coc >= r) {
			sum += texture(sTD2DInputs[0], suv);
			wsum += 1.0;
		}
	}
	fragColor = TDOutputSwizzle(sum / wsum);
}
'''


class _Builder:
	def __init__(self, comp, dim, extName, rebuild):
		self.comp = comp
		self.dim = dim
		self.is3d = dim == '3d'
		self.ext = extName
		self.title = 'camera_rig_' + dim
		self.D = dim.upper()
		self.camPage = 'Cameras ' + self.D
		self.pageNames = pageNames(self.D)
		self.rebuild = rebuild
		self.added = []
		core = comp.op('camrig_core')
		if core is None:
			raise ValueError('[camrig_setup] Text DAT "camrig_core" not found in %s (File = camrig_core.py)' % comp.path)
		self.M = core.module
		if getattr(self.M, 'CORE_VERSION', 0) < 10:
			raise ValueError('[camrig_setup] camrig_core is out of date. Press Reload File on its File page, then run again')
		if comp.op(extName) is None:
			raise ValueError('[camrig_setup] extension Text DAT "%s" not found in %s' % (extName, comp.path))
		self.pages = {p.name: p for p in comp.customPages}

	def log(self, *msg):
		print('[%s setup]' % self.title, *msg)

	# --- パラメータ ---
	def page(self, name):
		if name not in self.pages:
			self.pages[name] = self.comp.appendCustomPage(name)
		return self.pages[name]

	def exists(self, name):
		return getattr(self.comp.par, name, None) is not None

	def seqExists(self, name):
		try:
			if getattr(self.comp.seq, name, None) is not None:
				return True
		except Exception:
			pass
		return self.exists(name)

	@staticmethod
	def setDefault(p, value):
		p.default = value
		try:
			p.val = value
		except Exception:
			pass

	def addMenu(self, pg, name, label, names, labels, default):
		p = pg.appendMenu(name, label=label)[0]
		p.menuNames = list(names)
		p.menuLabels = list(labels)
		self.setDefault(p, default)
		return p

	def addFloat(self, pg, name, label, default, lo=None, hi=None, normMin=None, normMax=None):
		p = pg.appendFloat(name, label=label)[0]
		if lo is not None:
			p.min = lo
			p.clampMin = True
		if hi is not None:
			p.max = hi
			p.clampMax = True
		if normMin is not None:
			p.normMin = normMin
		if normMax is not None:
			p.normMax = normMax
		self.setDefault(p, default)
		return p

	def addToggle(self, pg, name, label, default=False):
		p = pg.appendToggle(name, label=label)[0]
		self.setDefault(p, default)
		return p

	def setv(self, name, value):
		p = getattr(self.comp.par, name, None)
		if p is None:
			self.log('parameter %s not found (value not set)' % name)
			return
		p.val = value

	def groupMenu(self):
		return [self.M.NONE] + list(INITIAL_GROUPS), ['(none)'] + list(INITIAL_GROUPS)

	def addCamPars(self, pg):
		"""Cam のブロックのパラメータを CAM_LAYOUT の順に作る (ラベル・セクションはあとで applyLayout が当てる)"""
		M = self.M
		gn, gl = self.groupMenu()
		is3d = self.is3d

		def name():
			self.setDefault(pg.appendStr('Name', label='Name')[0], 'cam')

		def motion():
			if is3d:
				self.addMenu(pg, 'Motion', 'Motion', M.MOTION_NAMES_3D, M.MOTION_LABELS_3D, '3d_static')
			else:
				self.addMenu(pg, 'Motion', 'Motion', M.MOTION_NAMES_2D, M.MOTION_LABELS_2D, '2d_static')

		def distance():
			if is3d:
				self.addFloat(pg, 'Distance', 'Distance', 10.0, lo=0.001, normMax=50.0)
			else:
				self.addFloat(pg, 'Distance', 'Distance', 2.0, lo=0.001, normMax=20.0)

		def position():
			for p, v in zip(pg.appendXYZ('Position', label='Position (Static)'), STATIC_POS):
				self.setDefault(p, v)

		def header(base):
			def mk():
				pg.appendHeader(base.capitalize(), label=base)
			return mk

		def rate(base, default=0.1):
			return lambda: self.addFloat(pg, base.capitalize(), base, default, lo=0.0, normMax=2.0)

		def amount(base, default=1.0):
			return lambda: self.addFloat(pg, base.capitalize(), base, default, lo=0.0, normMax=3.0)

		def phase(base):
			return lambda: self.addFloat(pg, base.capitalize(), base, 0.0, normMin=0.0, normMax=360.0)

		make = {
			'name': name,
			'group': lambda: self.addMenu(pg, 'Group', 'Group', gn, gl, M.NONE),
			'motion': motion,
			'rotstrength': lambda: self.addFloat(pg, 'Rotstrength', 'Rotation Strength', 0.0, lo=0.0, normMax=2.0),
			'rotoffset': lambda: self.addFloat(pg, 'Rotoffset', 'Rotation Offset (deg)', 0.0, normMin=-180.0, normMax=180.0),
			'orbitphase': phase('orbitphase'), 'flyphase': phase('flyphase'), 'dollyphase': phase('dollyphase'),
			'panphase': phase('panphase'), 'zoomphase': phase('zoomphase'), 'floatphase': phase('floatphase'),
			'target': lambda: self.addMenu(pg, 'Target', 'Target', ['lookat', 'focusop'], ['Look At', 'Focus OP'], 'lookat'),
			'lookat': lambda: pg.appendXYZ('Lookat', label='Look At'),
			'position': position,
			'focusop': lambda: pg.appendOP('Focusop', label='Focus OP'),
			'distance': distance,
			'orbitrate': lambda: self.addFloat(pg, 'Orbitrate', 'Speed (rev/s)', 0.1, normMin=-1.0, normMax=1.0),
			'orbitaxis': lambda: self.addMenu(pg, 'Orbitaxis', 'Axis', M.ORBIT_AXIS_NAMES, M.ORBIT_AXIS_LABELS, 'y'),
			'axisoffset': lambda: self.addFloat(pg, 'Axisoffset', 'Axis Offset', 2.5, normMin=-10.0, normMax=10.0),
			'flyrate': rate('flyrate'),
			'flysway': amount('flysway'),
			'theta': lambda: self.addFloat(pg, 'Theta', 'Theta', 0.0, normMin=-180.0, normMax=180.0),
			'phi': lambda: self.addFloat(pg, 'Phi', 'Phi', 15.0, normMin=-90.0, normMax=90.0),
			'dollyrate': rate('dollyrate'),
			'dollydepth': lambda: self.addFloat(pg, 'Dollydepth', 'Depth', 1.0, lo=0.0, hi=1.6, normMax=1.6),
			'panrate': rate('panrate'),
			'panamount': amount('panamount'),
			'zoomrate': rate('zoomrate'),
			'zoomamount': amount('zoomamount'),
			'floatrate': rate('floatrate'),
			'floatamount': amount('floatamount'),
		}
		for base, _, _ in CAM_LAYOUT[self.dim]:
			if base.startswith('hdr'):
				make[base] = header(base)
		for base, _, _ in CAM_LAYOUT[self.dim]:
			make[base]()

	def buildCamSeq(self):
		M = self.M
		seqName = M.CAM_SEQ
		blockSize = CAM_BLOCK_SIZE[self.dim]
		if self.seqExists(seqName):
			try:
				bs = int(getattr(self.comp.seq, seqName).blockSize)
				if bs != blockSize:
					self.log('!!! WARNING: Sequence %s Block Size is %d (expected %d). Run with rebuild=True' % (seqName, bs, blockSize))
			except Exception:
				pass
			return
		pg = self.page(self.camPage)
		try:
			pg.appendSequence(seqName, label=CAM_LABEL['Cam'].format(D=self.D))
			self.addCamPars(pg)                       # ここから blockSize 組が 1 ブロック
			seq = getattr(self.comp.seq, seqName)
			seq.blockSize = blockSize
			seq.numBlocks = 1
			for key, v in INITIAL_CAM[self.dim].items():
				self.setv('%s0%s' % (seqName, key), v)
			self.added.append(seqName)
			self.log('created Sequence %s' % seqName)
			self.log('  ', ', '.join(p.name for p in self.comp.customPars if p.name.startswith(seqName + '0')))
		except Exception as e:
			print(traceback.format_exc())
			try:
				self.page(self.camPage).destroy()
				self.pages.pop(self.camPage, None)
			except Exception:
				print(traceback.format_exc())
			raise RuntimeError('failed to create %s (partial pars removed): %r' % (seqName, e))

	def buildGroupSeq(self):
		seqName = self.M.GRP_SEQ
		if self.seqExists(seqName):
			return
		pg = self.page('Groups')
		try:
			pg.appendSequence(seqName, label=CAM_LABEL['Grp'].format(D=self.D))
			p = pg.appendStr('Label', label='Name')[0]
			self.setDefault(p, '')
			seq = getattr(self.comp.seq, seqName)
			seq.blockSize = 1
			seq.numBlocks = len(INITIAL_GROUPS)
			for i, name in enumerate(INITIAL_GROUPS):
				self.setv('%s%dlabel' % (seqName, i), name)
			self.added.append(seqName)
			self.log('created Sequence %s (%d blocks)' % (seqName, len(INITIAL_GROUPS)))
		except Exception as e:
			print(traceback.format_exc())
			raise RuntimeError('failed to create %s (retry with rebuild=True): %r' % (seqName, e))

	def buildSwitch(self):
		M = self.M
		pg = self.page('Switch')
		if not self.exists('Swgroup'):
			gn, gl = self.groupMenu()
			self.addMenu(pg, 'Swgroup', 'Active Group', gn, gl, INITIAL_GROUPS[0])
			self.added.append('Swgroup')
		if not self.exists('Sworder'):
			self.addMenu(pg, 'Sworder', 'Order', ['asc', 'desc', 'random'], ['Ascending', 'Descending', 'Random'], 'asc')
			self.added.append('Sworder')
		if not self.exists('Swupdate'):
			pg.appendPulse('Swupdate', label='Update')
			self.added.append('Swupdate')
		if not self.exists('Swindex'):
			p = pg.appendInt('Swindex', label='Index (0-based, 0 = first camera)')[0]
			p.min, p.max = 0, 15
			p.clampMin = p.clampMax = True
			p.normMin, p.normMax = 0, 15
			self.setDefault(p, 0)
			self.added.append('Swindex')
		if not self.exists('Swblendtime'):
			self.addFloat(pg, 'Swblendtime', 'Blend Time (s)', 1.0, lo=0.0, normMax=5.0)
			self.added.append('Swblendtime')
		if not self.exists('Swblendease'):
			self.addMenu(pg, 'Swblendease', 'Blend Ease', M.EASE_NAMES, M.EASE_NAMES, 'smooth')
			self.added.append('Swblendease')

	def buildImpact(self):
		M = self.M
		pg = self.page('Impact')
		if not self.exists('Impact'):
			pg.appendPulse('Impact', label='Impact (fires once per press)')
			self.added.append('Impact')
		if not self.exists('Impduration'):
			self.addFloat(pg, 'Impduration', 'Duration (s)', 1.0, lo=0.01, normMax=8.0)
			self.added.append('Impduration')
		if not self.exists('Impattack'):
			self.addFloat(pg, 'Impattack', 'Attack (fraction until peak)', 0.25, lo=0.05, hi=0.95)
			self.added.append('Impattack')
		for name, label, default in (('Impattackease', 'Attack Ease', 'smooth'),
									 ('Impreleaseease', 'Release Ease', 'expo_out'),
									 ('Impspinease', 'Spin Ease (spins during Attack)', 'smooth')):
			if not self.exists(name):
				self.addMenu(pg, name, label, M.EASE_NAMES, M.EASE_NAMES, default)
				self.added.append(name)
		if not self.exists('Impspin'):
			self.addFloat(pg, 'Impspin', 'Spin (deg, accumulates per impact)', 60.0, normMin=-180.0, normMax=180.0)
			self.added.append('Impspin')
		if not self.exists('Impspindir'):
			self.addMenu(pg, 'Impspindir', 'Spin Dir', ['cw', 'ccw', 'alternate', 'random'],
						 ['CW', 'CCW', 'Alternate', 'Random'], 'alternate')
			self.added.append('Impspindir')
		if not self.exists('Impzoom'):
			self.addFloat(pg, 'Impzoom', 'Zoom (-1 = 0.5x in, 1 = 2x out, scales %s)' % ('distance' if self.is3d else 'width'),
						  0.5, lo=-1.0, hi=1.0, normMin=-1.0, normMax=1.0)
			self.added.append('Impzoom')
		# Reset Spin (Impreset / Impresettime / Impresetease) は Control ページの Reset Rotation に統合したので消す
		for name in ('Impreset', 'Impresettime', 'Impresetease'):
			p = getattr(self.comp.par, name, None)
			if p is not None:
				p.destroy()
				self.log('removed %s (merged into Reset Rotation)' % name)
		if not self.exists('Impswitchpeak'):
			self.addToggle(pg, 'Impswitchpeak', 'Switch Peak (Update at peak, no blend)', False)
			self.added.append('Impswitchpeak')

	def buildRender(self):
		pg = self.page('Render')
		if not self.exists('Rendergeo'):
			p = pg.appendStr('Rendergeo', label='Geometry (paths / patterns, space separated; empty = preview_geo_%s)' % self.dim)[0]
			self.setDefault(p, '')
			self.added.append('Rendergeo')
		if self.is3d and not self.exists('Renderlights'):
			p = pg.appendStr('Renderlights', label='Lights (paths / patterns, space separated)')[0]
			self.setDefault(p, '')
			self.added.append('Renderlights')
		if not self.exists('Resolution1'):
			for p, v in zip(pg.appendInt('Resolution', label='Resolution', size=2), (1920, 1080)):
				p.min = 1
				p.clampMin = True
				p.normMax = 4096
				self.setDefault(p, v)
			self.added.append('Resolution')
		if not self.exists('Bgcolorr'):
			for p, v in zip(pg.appendRGBA('Bgcolor', label='Background'), (0.0, 0.0, 0.0, 1.0)):
				self.setDefault(p, v)
			self.added.append('Bgcolor')

	def buildEffects(self):
		"""3D: 共通の Shake / DOF (全カメラに掛かる)。以前 Render ページにあった Dofquality / Dofmaxradius は値を残して移す"""
		if not self.is3d:
			return
		pg = self.page('Effects')
		for name in ('Dofquality', 'Dofmaxradius'):
			p = getattr(self.comp.par, name, None)
			if p is not None and p.page.name != 'Effects':
				keep = (p.mode, p.val, p.expr)
				p.destroy()
				self.log('moving %s to page Effects' % name)
				self._moved = getattr(self, '_moved', {})
				self._moved[name] = keep
		if not self.exists('Fxfov'):
			self.addFloat(pg, 'Fxfov', 'FOV (deg)', 45.0, lo=1.0, hi=170.0, normMin=10.0, normMax=120.0)
			self.added.append('Fxfov')
		if not self.exists('Fxshake'):
			self.addToggle(pg, 'Fxshake', 'Shake')
			self.added.append('Fxshake')
		if not self.exists('Fxshakespeed'):
			self.addFloat(pg, 'Fxshakespeed', 'Shake Speed', 1.0, lo=0.0, normMax=4.0)
			self.added.append('Fxshakespeed')
		if not self.exists('Fxshakeamount'):
			self.addFloat(pg, 'Fxshakeamount', 'Shake Amount', 0.5, lo=0.0, normMax=3.0)
			self.added.append('Fxshakeamount')
		if not self.exists('Fxdof'):
			self.addToggle(pg, 'Fxdof', 'DOF')
			self.added.append('Fxdof')
		if not self.exists('Fxaperture'):
			self.addFloat(pg, 'Fxaperture', 'Aperture', 0.5, lo=0.0, normMax=2.0)
			self.added.append('Fxaperture')
		if not self.exists('Dofquality'):
			p = pg.appendInt('Dofquality', label='DOF Quality (samples)')[0]
			p.min, p.max = 8, 128
			p.clampMin = p.clampMax = True
			self.setDefault(p, 32)
			self.added.append('Dofquality')
		if not self.exists('Dofmaxradius'):
			self.addFloat(pg, 'Dofmaxradius', 'DOF Max Radius (fraction of height)', 0.02, lo=0.0, normMax=0.1)
			self.added.append('Dofmaxradius')
		for name, (mode, val, expr) in getattr(self, '_moved', {}).items():
			p = getattr(self.comp.par, name)
			if mode == ParMode.EXPRESSION:
				p.expr = expr
				p.mode = mode
			else:
				p.val = val
		# Shake / DOF を切っているときは、その下のパラメータを無効にする (式は TD が評価する)
		for names, flag in ((('Fxshakespeed', 'Fxshakeamount'), 'Fxshake'),
							(('Fxaperture', 'Dofquality', 'Dofmaxradius'), 'Fxdof')):
			for name in names:
				p = getattr(self.comp.par, name)
				e = 'me.par.%s.eval()' % flag
				if hasattr(p, 'enableExpr'):
					if p.enableExpr != e:
						p.enableExpr = e

	def buildControl(self):
		pg = self.page('Control')
		items = [('Rebuildcams', 'Rebuild Cameras')]
		if self.is3d:
			items.append(('Checkrotation', 'Check Rotation'))
		for name, label in items:
			if not self.exists(name):
				pg.appendPulse(name, label=label)
				self.added.append(name)
		# Rotation Strength で足した角度を全カメラ 0 度へ戻す (Reset Rotation Time 秒かけて Ease で)
		if not self.exists('Rotreset'):
			pg.appendPulse('Rotreset', label='Reset Rotation (all cameras + impact spin)')
			self.added.append('Rotreset')
		if not self.exists('Rotresettime'):
			self.addFloat(pg, 'Rotresettime', 'Reset Rotation Time (s)', 0.5, lo=0.0, normMax=3.0)
			self.added.append('Rotresettime')
		if not self.exists('Rotresetease'):
			self.addMenu(pg, 'Rotresetease', 'Reset Rotation Ease', self.M.EASE_NAMES, self.M.EASE_NAMES, 'smooth')
			self.added.append('Rotresetease')
		# 廃止: Activecams (Active Group のカメラの一覧。長くて見切れるので Activegroup + Swap のメニューにした)
		old = getattr(self.comp.par, 'Activecams', None)
		if old is not None:
			old.destroy()
			self.log('removed obsolete parameter Activecams')
		# Active Group (表示専用): Switch ページの Swgroup のラベルを式で参照する
		if not self.exists('Activegroup'):
			self.setDefault(pg.appendStr('Activegroup', label='Active Group')[0], '')
			self.added.append('Activegroup')
		p = self.comp.par.Activegroup
		expr = "me.par.Swgroup.menuLabels[me.par.Swgroup.menuIndex] if me.par.Swgroup.menuNames else ''"
		if p.mode != ParMode.EXPRESSION or p.expr != expr:
			p.expr = expr
			p.mode = ParMode.EXPRESSION
		try:
			p.readOnly = True
		except Exception as e:
			self.log('cannot make Activegroup read-only: %r' % e)
		# Swap A / B: Active Group のカメラのメニュー (項目名 = ブロック番号。項目は拡張が書き換える)。以前の Int は作り直す
		for name in ('Reordera', 'Reorderb'):
			p = getattr(self.comp.par, name, None)
			if p is not None and not p.isMenu:
				p.destroy()
				self.log('rebuilt %s from Int to Menu' % name)
			if not self.exists(name):
				self.addMenu(pg, name, name, [self.M.NONE], ['(none)'], self.M.NONE)
				self.added.append(name)
			# 項目は Table DAT swap_menu から読む (拡張は表だけを書き換える。メニューの定義を書き換えると
			# パラメータのダイアログが作り直されてスクロールが先頭に戻るため)
			p = getattr(self.comp.par, name)
			if p.menuSource != SWAP_MENU_SOURCE:
				p.menuSource = SWAP_MENU_SOURCE
		if not self.exists('Reorderswap'):
			pg.appendPulse('Reorderswap', label='Swap Cameras')
			self.added.append('Reorderswap')
		# グループ単位: カメラをグループの並びにまとめる / グループ A と B を入れ替える (グループの並びとカメラのまとまり)
		if not self.exists('Reordersort'):
			pg.appendPulse('Reordersort', label='Sort Cameras by Group')
			self.added.append('Reordersort')
		gn, gl = list(INITIAL_GROUPS), list(INITIAL_GROUPS)
		for name, k in (('Reordergroupa', 0), ('Reordergroupb', 1)):
			if not self.exists(name):
				self.addMenu(pg, name, name, gn, gl, gn[k])
				self.added.append(name)
		if not self.exists('Reordergroupswap'):
			pg.appendPulse('Reordergroupswap', label='Swap Groups')
			self.added.append('Reordergroupswap')
		e = 'me.seq.%s.numBlocks >= 2' % self.M.GRP_SEQ      # グループが 2 つ以上のときだけ有効
		for name in ('Reordergroupa', 'Reordergroupb', 'Reordergroupswap'):
			p = getattr(self.comp.par, name)
			if p.enableExpr != e:
				p.enableExpr = e

	def buildPreset(self):
		pg = self.page('Preset')
		if not self.exists('Jsonfile'):
			f = pg.appendFile('Jsonfile', label='JSON File')[0]
			f.default = f.val = 'camera_rig_%s_preset.json' % self.dim
			self.added.append('Jsonfile')
		for name, label in (('Jsonexport', 'Export JSON'), ('Jsonimport', 'Import JSON'), ('Jsonmerge', 'Merge JSON (append cameras)')):
			if not self.exists(name):
				pg.appendPulse(name, label=label)
				self.added.append(name)

	def applyLayout(self):
		"""ラベル・セクション・見出しを CAM_LAYOUT / PAGE_LAYOUT に合わせ、Cam 以外のページは並びも合わせる (実行のたびに行う)"""
		M = self.M
		comp = self.comp
		D = self.D

		def setLook(p, label, section):
			if p.label != label:
				p.label = label
			if bool(p.startSection) != bool(section):
				p.startSection = section

		for seqName in (M.CAM_SEQ, M.GRP_SEQ):
			p = getattr(comp.par, seqName, None)
			if p is not None:
				setLook(p, CAM_LABEL[seqName].format(D=D), False)
		# Sequence のブロック (全ブロック): <Seq><i><基本名> (Lookat は lookatx/y/z)
		for seqName, layout in ((M.CAM_SEQ, CAM_LAYOUT[self.dim]), (M.GRP_SEQ, GRP_LAYOUT)):
			look = {base: (label, sec) for base, label, sec in layout}
			rx = re.compile(r'^%s\d+(.+)$' % seqName)
			for p in comp.customPars:
				m = rx.match(p.name)
				if not m:
					continue
				key = m.group(1)
				if key not in look and key[:-1] in look and key[-1] in 'xyzw':
					key = key[:-1]
				if key in look:
					setLook(p, *look[key])
			# 並び: Sequence のブロックの中は作り直さないと変えられないので、違っていたら知らせる
			order = [g.name[len(seqName) + 1:] for g in self._blockGroups(seqName)]
			want = [base for base, _, _ in layout]
			if order and order != want:
				self.log('!!! Sequence %s block order differs from the current layout (run with rebuild=True; keep values via Export / Import JSON)' % seqName)
		# Cam 以外のページ
		for pageName, layout in PAGE_LAYOUT.items():
			pg = self.pages.get(pageName)
			if pg is None:
				continue
			names = []
			for gname, label, sec in layout:
				if gname.startswith('Header') and not self.exists(gname):
					pg.appendHeader(gname, label=label.format(D=D))
				ps = [p for p in pg.pars if p.parGroup.name == gname]
				if not ps:
					continue
				for i, p in enumerate(ps):
					setLook(p, label.format(D=D), sec and i == 0)
				names.append(gname)
			cur = []
			for p in pg.pars:
				if p.parGroup.name not in cur:
					cur.append(p.parGroup.name)
			rest = [n for n in cur if n not in names]
			if cur != names + rest:
				try:
					pg.sort(*(names + rest))
				except Exception as e:
					self.log('skipped reordering page %s: %r' % (pageName, e))

	def _blockGroups(self, seqName):
		"""Sequence のブロック 0 のパラメータ組 (作った順)"""
		out = []
		pre = seqName + '0'
		for pg in self.comp.customPages:
			for p in pg.pars:
				g = p.parGroup
				if g.name.startswith(pre) and g not in out:
					out.append(g)
		return out

	def sortPages(self):
		try:
			cur = [p.name for p in self.comp.customPages]
			it = iter([n for n in self.pageNames if n in cur])
			order = [next(it) if n in self.pageNames else n for n in cur]
			if order != cur:
				self.comp.sortCustomPages(*order)
		except Exception as e:
			self.log('skipped page reorder:', e)

	def fixMotionMenus(self):
		"""既存のカメラの Motion のメニューを今の一覧に合わせる (廃止したモーションは読み替える)"""
		M = self.M
		names = M.MOTION_NAMES_3D if self.is3d else M.MOTION_NAMES_2D
		labels = M.MOTION_LABELS_3D if self.is3d else M.MOTION_LABELS_2D
		for p in self.comp.customPars:
			if not re.match(r'^%s\d+motion$' % M.CAM_SEQ, p.name):
				continue
			old = str(p.eval())
			p.menuNames = list(names)
			p.menuLabels = list(labels)
			new = M.PRESET_MOTION_ALIAS.get(old, old)
			if old == '2d_rotate':
				# 廃止した Rotate: 回転の速さを Rotation Strength に足す (Static + Rotation Strength と同じ)
				pre = p.name[:-len('motion')]
				blk = {}
				for key in ('rotaterate', 'motionspeed', 'motionamount', 'rotstrength'):
					q = getattr(self.comp.par, pre + key, None)
					if q is not None and q.mode == ParMode.CONSTANT:
						blk[key] = q.eval()
				q = getattr(self.comp.par, pre + 'rotstrength', None)
				if q is not None and q.mode == ParMode.CONSTANT:
					q.val = M.rotateToStrength(blk)
					self.log('%s: Rotate replaced with Static + Rotation Strength %g' % (p.name, q.eval()))
			if new != old or old not in names:
				p.val = new if new in names else names[0]
				self.log('%s: motion %s replaced with %s' % (p.name, old, p.eval()))

	# --- オペレーター ---
	def node(self, name, optype, x, y):
		o = self.comp.op(name)
		if o is None:
			o = self.comp.create(optype, name)
			o.nodeX = x
			o.nodeY = y
			self.log('created:', o.path)
		return o

	def setParAny(self, o, names, val, label, expr=False):
		for n in names:
			p = getattr(o.par, n, None)
			if p is None:
				continue
			try:
				if expr:
					if p.mode != ParMode.EXPRESSION or p.expr != val:
						p.expr = val
						p.mode = ParMode.EXPRESSION
				elif p.eval() != val:
					p.val = val
				return True
			except Exception as e:
				self.log('cannot set %s.%s: %r' % (o.name, n, e))
				return False
		self.log('%s has no %s parameter (candidates: %s). Set it to %s manually' % (o.name, label, ' / '.join(names), val))
		return False

	@staticmethod
	def setText(dat, text):
		if dat.text != text:
			dat.text = text

	def connectInput(self, o, src, index=0):
		try:
			if len(o.inputs) > index and o.inputs[index] is src:
				return
			o.inputConnectors[index].connect(src)
		except Exception as e:
			self.log('cannot connect %s input to %s (%r). Connect it manually' % (o.name, src.name, e))

	def fill(self, text, **kw):
		text = text.replace('@@EXT@@', self.ext).replace('@@T@@', self.dim).replace('@@TITLE@@', self.title)
		for k, v in kw.items():
			text = text.replace('@@%s@@' % k, v)
		return text

	def makeScript(self, name, text, x, y, src):
		isNew = self.comp.op(name) is None
		s = self.node(name, scriptCHOP, x, y)
		cb = self.comp.op(name + '_callbacks')     # Script CHOP の作成時に自動で作られる (位置は重なるので置き直す)
		if cb is None:
			cb = self.comp.create(textDAT, name + '_callbacks')
			isNew = True
		if isNew:
			cb.nodeX = x
			cb.nodeY = y - 150
		self.setText(cb, text)
		p = getattr(s.par, 'callbacks', None)
		if p is None:
			self.log('%s has no callbacks parameter. Set it to %s manually' % (s.name, cb.name))
		elif p.eval() != cb:
			p.val = cb.name
		self.connectInput(s, src)
		return s

	def previewGeo(self, name, x, y, parts):
		isNew = self.comp.op(name) is None
		g = self.node(name, geometryCOMP, x, y)
		if isNew:
			for c in list(g.children):
				c.destroy()
		merge = g.op('merge1') or g.create(mergeSOP, 'merge1')
		merge.nodeX, merge.nodeY = 300, 0
		for i, (sname, stype, pars) in enumerate(parts):
			s = g.op(sname) or g.create(stype, sname)
			s.nodeX, s.nodeY = 0, -i * 150
			for k, v in pars.items():
				self.setParAny(s, (k,), v, k)
			self.connectInput(merge, s, i)
		merge.render = merge.display = True
		if self.comp.op('preview_mat') is not None:
			self.setParAny(g, ('material',), 'preview_mat', 'Material')
		return g

	def renderOpsExpr(self, parName, default):
		return ("parent().ext.%s.RenderOps('%s', '%s') if hasattr(parent().ext, '%s') else '%s'"
				% (self.ext, parName, default, self.ext, default))

	def setupRender(self, r, geoDefault):
		self.setParAny(r, ('camera',), 'cam_out_' + self.dim, 'Camera')
		self.setParAny(r, ('geometry',), self.renderOpsExpr('Rendergeo', geoDefault), 'Geometry', expr=True)
		if self.is3d:
			self.setParAny(r, ('lights',), self.renderOpsExpr('Renderlights', ''), 'Lights', expr=True)
		else:
			self.setParAny(r, ('lights',), '', 'Lights')
		self.setParAny(r, ('outputresolution',), 'custom', 'Output Resolution')
		self.setParAny(r, ('resolutionw',), 'parent().par.Resolution1', 'Resolution W', expr=True)
		self.setParAny(r, ('resolutionh',), 'parent().par.Resolution2', 'Resolution H', expr=True)
		for ch in 'rgba':
			self.setParAny(r, ('bgcolor' + ch,), 'parent().par.Bgcolor' + ch, 'Background ' + ch, expr=True)

	def buildNodes(self):
		M = self.M
		clock = self.node('clock', constantCHOP, -600, 300)
		self.setParAny(clock, ('name0',), 'clock', 'name0')
		self.setParAny(clock, ('value0',), 'absTime.frame % 100000', 'value0', expr=True)

		sm = self.node('swap_menu', tableDAT, -600, -150)
		if sm.numRows < 1 or sm[0, 0].val != 'name':
			sm.clear()
			sm.appendRows([['name', 'label'], [M.NONE, '(none)']])

		st = self.node('rig_state', tableDAT, -600, 0)
		if st.numRows != len(M.STATE_ROWS) + 1 or st.numCols != 2:
			st.clear()
			st.appendRow(['key', 'value'])
			for key in M.STATE_ROWS:
				st.appendRow([key, M.STATE_DEFAULTS[key]])

		self.makeScript('cams', self.fill(CAMS_TEXT), -300, 300, clock)
		self.makeScript('outs', self.fill(OUTS_TEXT), 0, 300, clock)
		state = self.makeScript('state', self.fill(STATE_TEXT, CHANS=' '.join(M.stateChans(self.dim))), 300, 300, clock)

		self.node('preview_mat', wireframeMAT, 600, -100)
		if self.is3d:
			self.previewGeo('preview_geo_3d', 600, -300, [
				('box1', boxSOP, {'sizex': 2, 'sizey': 2, 'sizez': 2}),
				('grid1', gridSOP, {'orient': 'zx', 'sizex': 20, 'sizey': 20, 'rows': 21, 'cols': 21}),
			])
		else:
			self.previewGeo('preview_geo_2d', 600, -300, [
				('grid1', gridSOP, {'orient': 'xy', 'sizex': 4, 'sizey': 4, 'rows': 9, 'cols': 9}),
				('circle1', circleSOP, {'radx': 0.5, 'rady': 0.5}),
			])

		render = self.node('render_' + self.dim, renderTOP, 900, -300)
		self.setupRender(render, 'preview_geo_' + self.dim)
		final = render
		if self.is3d:
			final = self.buildDof(render)

		# out1 (TOP) / out2 (状態の CHOP) は上から下へ (Out の接続口の順はノードの位置で決まる)
		out1 = self.node('out1', outTOP, 600, 500)
		out2 = self.node('out2', outCHOP, 600, 400)
		self.connectInput(out1, final)
		self.connectInput(out2, state)
		out1.nodeX, out1.nodeY = 600, 500
		out2.nodeX, out2.nodeY = 600, 400

	def buildDof(self, render3d):
		self.setParAny(render3d, ('depthformat', 'depthbufferformat'), 'float32', 'Depth Buffer Format (32-bit float)')
		depth = self.node('depth_3d', depthTOP, 1200, -400)
		self.setParAny(depth, ('rendertop',), 'render_3d', 'Render TOP')
		self.setParAny(depth, ('depthspace',), 'cameraspace', 'Depth Space')
		self.setParAny(depth, ('pixelformat',), 'r32float', 'Pixel Format (depth)')
		self.setParAny(depth, ('format',), 'mono32float', 'Pixel Format (common)')
		# glslmultiTOP は作成時に docked DAT (dof_3d_pixel ...) を自動で作る。先に TOP を作ってから dof_3d_pixel に書く
		dofNew = self.comp.op('dof_3d') is None
		dof = self.node('dof_3d', glslmultiTOP, 1500, -300)
		for n in ('dof_3d_compute', 'dof_3d_pixel1', 'dof_3d_compute1', 'dof_3d_info1'):
			c = self.comp.op(n)
			if c is not None:
				c.destroy()
		px = self.comp.op('dof_3d_pixel') or self.node('dof_3d_pixel', textDAT, 1500, -500)
		if dofNew:
			px.nodeX, px.nodeY = 1500, -500
		self.setParAny(px, ('language',), 'glsl', 'Language')
		self.setText(px, DOF_PIXEL_TEXT)
		self.setParAny(dof, ('pixeldat',), 'dof_3d_pixel', 'Pixel Shader DAT')
		self.setParAny(dof, ('outputresolution',), 'useinput', 'Output Resolution')
		self.setParAny(dof, ('format',), 'rgba16float', 'Pixel Format')
		self.connectInput(dof, render3d, 0)
		self.connectInput(dof, depth, 1)
		try:
			if dof.seq.vec.numBlocks < 2:
				dof.seq.vec.numBlocks = 2
		except Exception as e:
			self.log('cannot set dof_3d Vectors block count (%r). Set it to 2 manually' % e)
		vecs = (
			('uFocus', ("parent().op('outs')['focus'][0]",
						"parent().op('outs')['aperture'][0] * parent().op('outs')['dof'][0] * %g" % APERTURE_SCALE,
						'parent().par.Dofmaxradius',
						'parent().par.Dofquality')),
			('uClip', ("parent().op('cam_out_3d').par.near if parent().op('cam_out_3d') else 0.1",
					   "parent().op('cam_out_3d').par.far if parent().op('cam_out_3d') else 1000",
					   '0', '0')),
		)
		for i, (uname, exprs) in enumerate(vecs):
			self.setParAny(dof, ('vec%dname' % i,), uname, 'Vector %d Name' % i)
			for ch, e in zip('xyzw', exprs):
				self.setParAny(dof, ('vec%dvalue%s' % (i, ch),), e, 'Vector %d value%s' % (i, ch), expr=True)
		return dof

	def buildWatchers(self):
		px = self.node('parexec', parameterexecuteDAT, -600, -300)
		pars = PAREXEC_PARS if self.is3d else PAREXEC_PARS.replace(' Checkrotation', '')
		self.setText(px, self.fill(PAREXEC_TEXT, PARS=pars))
		p = getattr(px.par, 'op', None)
		if p is None:
			self.log("parexec has no OP parameter. Set it to '..' manually")
		elif p.mode != ParMode.CONSTANT or str(p.val) != '..':
			p.mode = ParMode.CONSTANT
			p.val = '..'
		self.setParAny(px, ('pars', 'parameters'), pars, 'Parameters')
		self.setParAny(px, ('valuechange',), True, 'Value Change')
		self.setParAny(px, ('onpulse',), True, 'On Pulse')
		self.watcher('cam_pars', self.M.CAM_SEQ + '*', 'OnCamTable', -600, -500)
		self.watcher('grp_pars', self.M.GRP_SEQ + '*', 'OnGroupTable', -600, -700)

	def watcher(self, parName, pattern, method, x, y):
		"""Parameter DAT (この COMP の pattern を表にする) + DAT Execute DAT (onTableChange -> method)。
		   Sequence のブロックの増減は Parameter Execute DAT に届かないので、表の行の増減で受け取る"""
		pd = self.node(parName, parameterDAT, x, y)
		p = getattr(pd.par, 'ops', None) or getattr(pd.par, 'op', None)   # Parameter DAT の OP の名前は ops
		if p is None:
			self.log("%s has no OP parameter. Set it to '..' manually" % parName)
		elif p.mode != ParMode.CONSTANT or p.eval() is None or str(p.val) != '..':
			p.mode = ParMode.CONSTANT
			p.val = '..'
		self.setParAny(pd, ('parameters', 'pars'), pattern, 'Parameters')
		self.setParAny(pd, ('custom',), True, 'Custom Parameters')
		self.setParAny(pd, ('builtin', 'builtins'), False, 'Built-in Parameters')
		try:
			pd.viewer = True        # どこにも表示されない DAT は cook されないことがあるので、ビューアーを有効にする
		except Exception:
			pass
		ex = self.node(parName + '_exec', datexecuteDAT, x + 300, y)
		self.setText(ex, self.fill(TABLE_EXEC_TEXT, METHOD=method, NAME=parName + '_exec'))
		self.setParAny(ex, ('dat',), parName, 'DAT')
		self.setParAny(ex, ('tablechange',), True, 'Table Change')
		self.setParAny(ex, ('active',), True, 'Active')

	def refreshSeqTemplates(self):
		"""Sequence を作り直したとき (rebuild=True) の古い定義の上書き。
		   TD は Sequence のブロック番号ごとに定義 (ラベル・メニューの項目・既定値など) を覚えていて、ページを消して同じ名前の
		   Sequence を作り直しても、前にあった番号のブロックを足すと古い定義で作られる (2026-12-28 確認)。
		   定義の共有は「ブロック 0 と新しい番号のブロック」と「古い定義の残った番号のブロック」に分かれていて、
		   あるブロックに「違う値を書いてから戻す」と同じ側のブロックにだけ書き込まれる (同じ値の代入は無視される)。
		   そこで前のブロック数まで増やし、全ブロックで定義を書き直してから (値は変えない)、ブロック数を戻す"""
		M = self.M
		for seqName, keep in ((M.CAM_SEQ, 1), (M.GRP_SEQ, len(INITIAL_GROUPS))):
			n = self.staleBlocks.get(seqName, 0)
			seq = getattr(self.comp.seq, seqName, None)
			if seq is None or n <= 1:
				continue
			try:
				seq.numBlocks = max(n, keep)
				rx = re.compile(r'^%s0(?!\d)' % seqName)
				for p in [q for q in self.comp.customPars if rx.match(q.name)]:
					rest = p.name[len(seqName) + 1:]
					for i in range(seq.numBlocks):
						q = getattr(self.comp.par, '%s%d%s' % (seqName, i, rest), None)
						if q is not None:
							self._forceDef(q, p)
				seq.numBlocks = keep
				self.log('refreshed block definitions of Sequence %s (%d old blocks)' % (seqName, n))
			except Exception as e:
				print(traceback.format_exc())
				self.log('!!! cannot refresh Sequence %s block definitions: %r' % (seqName, e))

	@staticmethod
	def _forceDef(p, ref):
		"""p の定義を一度違う値にしてから ref (ブロック 0 の同じパラメータ) の定義にする (p と定義を共有するブロックにも入る)。値は変えない"""
		try:
			val = p.val
		except Exception:
			val = None

		def flip(attr, dummy):
			try:
				v = getattr(ref, attr)
			except Exception:
				return
			if v is None:
				return
			try:
				setattr(p, attr, dummy(v))
				setattr(p, attr, v)
			except Exception:
				pass
		flip('label', lambda v: v + ' ')
		if p.isMenu:
			flip('menuNames', lambda v: list(v) + ['__tmp__'])
			flip('menuLabels', lambda v: list(v) + ['__tmp__'])
		num = lambda v: v + 1 if isinstance(v, (int, float)) and not isinstance(v, bool) else v
		if p.isNumber:
			for attr in ('default', 'min', 'max', 'normMin', 'normMax'):
				flip(attr, num)
			for attr in ('clampMin', 'clampMax'):
				flip(attr, lambda v: not v)
		elif p.isString:
			flip('default', lambda v: str(v) + '_')
		elif p.isToggle:
			flip('default', lambda v: not v)
		flip('startSection', lambda v: not v)
		flip('enableExpr', lambda v: 'True' if v != 'True' else 'False')
		try:
			if val is not None and p.style != 'Header' and p.val != val:
				p.val = val
		except Exception:
			pass

	def applyEnableExprs(self):
		"""Cam のブロックの enableExpr (全ブロック共有なのでブロック 0 に書く。拡張の _applyEnable と同じ)"""
		M = self.M
		for base, expr in M.enableRules(self.dim):
			for p in self.comp.customPars:
				if re.match(r'^%s0%s[xyzw]?$' % (M.CAM_SEQ, base), p.name) and p.enableExpr != expr:
					p.enableExpr = expr

	def run(self):
		self.log('target:', self.comp.path)
		self.staleBlocks = {}
		if self.rebuild:
			for seqName in (self.M.CAM_SEQ, self.M.GRP_SEQ):
				try:
					self.staleBlocks[seqName] = int(getattr(self.comp.seq, seqName).numBlocks)
				except Exception:
					pass
			for name in self.pageNames + ('Cameras',):     # Cameras = 2026-12-13 の分割直後のページ名
				if name in self.pages:
					self.pages.pop(name).destroy()
		self.buildCamSeq()
		self.fixMotionMenus()
		self.buildGroupSeq()
		self.buildSwitch()
		self.buildImpact()
		self.buildEffects()
		self.buildRender()
		self.buildControl()
		self.buildPreset()
		self.sortPages()
		self.applyLayout()
		self.applyEnableExprs()
		self.refreshSeqTemplates()
		self.buildNodes()
		self.buildWatchers()
		if self.added:
			self.log('added parameters:', ', '.join(self.added))
		self.log("done. On the Extensions page set Extension 1 Object = op('./%s').module.%s(me) and press Re-Init Extensions"
				 % (self.ext, self.ext))


def Setup(comp, dim, extName, rebuild=False):
	"""comp に camera_rig (次元 dim = '3d' / '2d') のパラメータと内部のオペレーターを作る"""
	if dim not in ('3d', '2d'):
		raise ValueError('[camrig_setup] dim must be "3d" or "2d": %r' % dim)
	if comp is None or not hasattr(comp, 'customPages'):
		raise ValueError('[camrig_setup] target COMP not found: %r' % comp)
	_Builder(comp, dim, extName, rebuild).run()
