# camrig — camera_rig_3d / camera_rig_2d の共通ライブラリ

`camera_rig_3d`（3D カメラ）と `camera_rig_2d`（2D カメラ）の tox が共通で使うコードです。

| ファイル | 中身 |
|---|---|
| [camrig_core.py](camrig_core.py) | カメラの計算（モーション・ブレンド・インパクト・イージング）と、拡張の基底クラス `CameraRigBase` |
| [camrig_setup.py](camrig_setup.py) | カスタムパラメータと内部のオペレーターを作るセットアップ `Setup(comp, dim, extName, rebuild=False)` |

## tox の中の構成

各モジュールの Base COMP の中に、次の Text DAT を置きます。

| Text DAT | File |
|---|---|
| `camrig_core` | `lib/camrig/camrig_core.py` |
| `camrig_setup` | `lib/camrig/camrig_setup.py` |
| `CameraRig3dExt` / `CameraRig2dExt` | 拡張（`CameraRigBase` を継承して `T = '3d'` / `'2d'` を決めるだけ） |
| `setup_pars` | `Setup()` を呼ぶだけの数行 |

ライブラリを更新したあとは、`setup_pars` を実行し直して（足りないパラメータが追加されます）、Re-Init Extensions を押してください。

## パラメータ名（3D / 2D 共通）

| ページ | パラメータ |
|---|---|
| Cameras 3D / Cameras 2D | Sequence `Cam`（ブロック: Name / Group / Motion / Motionspeed / Motionamount / …） |
| Groups | Sequence `Grp`（ブロック: Label） |
| Switch | Swgroup / Sworder / Swupdate / Swindex / Swblendtime / Swblendease |
| Impact | Impact（Pulse）/ Impduration / Impattack / Impattackease / Impreleaseease / Impspinease / Impspin / Impspindir / Impzoom / Impswitchpeak / Impreset（Pulse。インパクトで足した回転を基準の角度へ戻す）/ Impresettime / Impresetease |
| Render | Rendergeo / Renderlights（3D）/ Resolution / Bgcolor / Dofquality・Dofmaxradius（3D） |
| Control | Rebuildcams / Checkrotation（3D）/ Activegroup（読み取り専用。Swgroup の名前を式で表示）/ Reordera・Reorderb（Swap A / B。Active Group のカメラのメニュー「番号: カメラ名 (モーション)」。項目名 = ブロック番号）・Reorderswap（A と B を入れ替える。今のカメラは入れ替え後の番号に付いていく） |
| Preset | Jsonfile / Jsonexport / Jsonimport |

並び・セクション・見出し・ラベルは camrig_setup.py の `CAM_LAYOUT` / `PAGE_LAYOUT` で決めています（VISTA_SCENE/camera_rig で手直しした形式）。setup は実行のたびに、既存のパラメータにもラベル・セクション・並びを当て直します。ただし Sequence のブロックの中の並びは、作り直さないと変わりません（setup が警告を出します。`rebuild=True` で作り直し、値は Export / Import JSON で戻します）。

出力: `out1` = 映像（TOP）、`out2` = 状態（CHOP）。チャンネル名の末尾に次元が付きます（3D と 2D の out2 を Merge しても重ならないように）。

| チャンネル | 中身 |
|---|---|
| cam / prev | 今 / 直前のカメラ（0 始まり、なし = -1） |
| blend / group / count / impact | ブレンドの進み 0〜1 / Active Group の番号 / カメラの台数 / インパクト 0〜1 |
| tx ty tz | 出力カメラの位置 |
| theta / phi | 注視点から見たカメラの向き（度。Fly-through の Theta / Phi と同じ規約。2D は +Z から見るので常に 0 / 0） |
| speed | カメラの位置の速さ（単位/秒） |
| viewspeed（3D のみ） | 視線の角速度（度/秒） |

例: `cam3d` `tx3d` `theta3d` `speed2d`。

## プリセット（version 5）

```json
{"format": "camera_rig_preset", "version": 5, "dim": "3d",
 "cameras": [...], "groups": [...], "switch": {...}, "impact": {...}}
```

3D / 2D が 1 つだった旧 camera_rig のファイル（version 4 以前）も読めます。そのモジュールの次元の部分だけを読みます（S3d* / S2d* → Sw*、I3d* / I2d* → Imp*）。
