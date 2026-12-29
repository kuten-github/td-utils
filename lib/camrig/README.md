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
| Cameras 3D / Cameras 2D | Sequence `Cam`（ブロック: 共通の Name / Group / Motion / … / Rotstrength のあとに、モーションごとの見出し `Hdr*` とそのモーションのパラメータ。下の表） |
| Groups | Sequence `Grp`（ブロック: Label） |
| Switch | Swgroup / Sworder / Swupdate / Swindex / Swblendtime / Swblendease |
| Impact | Impact（Pulse）/ Impduration / Impattack / Impattackease / Impreleaseease / Impspinease / Impspin / Impspindir / Impzoom / Impswitchpeak（インパクトで足した回転は Control ページの Reset Rotation で戻す） |
| Effects（3D） | 全カメラ共通の FOV / Shake / DOF: Fxfov（FOV。Dolly Zoom はこの FOV を基準に補正）/ Fxshake / Fxshakespeed / Fxshakeamount / Fxdof / Fxaperture / Dofquality / Dofmaxradius（Shake / DOF を切ると下のパラメータは無効） |
| Render | Rendergeo / Renderlights（3D）/ Resolution / Bgcolor |
| Control | Rebuildcams / Checkrotation（3D）/ Rotreset（Reset Rotation: Rotation Strength で足した角度を全カメラ 0 度へ戻し、インパクトで足した回転（Spin）も 0 へ戻す。以前の Reset Spin（Impreset / Impresettime / Impresetease）は v1.07 でここに統合して廃止）・Rotresettime・Rotresetease（両方の戻りに使う） / Activegroup（読み取り専用。Swgroup の名前を式で表示）/ Reordera・Reorderb（Swap A / B。全カメラのメニュー「番号: カメラ名」。グループでは絞らない（グループを変えるたびに項目が変わらないように）。項目は Table DAT `swap_menu` から `menuSource` で読み、拡張は表だけを書き換える（メニューの定義を書き換えるとパラメータのダイアログのスクロールが先頭に戻るため）。項目名 = ブロック番号）・Reorderswap（A と B を入れ替える。今のカメラは入れ替え後の番号に付いていく）/ Reordersort（Sort Cameras by Group: カメラのブロックを Groups ページのグループの順にまとめる。グループ内は今の順、(none) は最後）/ Reordergroupa・Reordergroupb・Reordergroupswap（Swap Group A / B / Swap Groups: グループ A と B の並びを入れ替え、カメラもグループのまとまりごと入れ替える。グループが 2 つ未満のときは無効） |
| Preset | Jsonfile / Jsonexport / Jsonimport / Jsonmerge（Merge JSON: ファイルのカメラを今のカメラの後ろに足す） |

カメラのブロックの補足:

Cam のブロック（CORE_VERSION 10）:

| | 3D | 2D |
|---|---|---|
| 共通 | Name / Group / Motion / Target / Lookat / Focusop / Distance / Rotstrength / Rotoffset | Name / Group / Motion / Distance / Rotstrength / Rotoffset |
| 見出しとその下 | **Static**: Position（XYZ）<br>**Orbit**: Orbitrate（周/秒）/ Orbitphase / Orbitaxis / Axisoffset<br>**Fly-through**: Flyrate（往復/秒）/ Flyphase / Flysway / Theta / Phi<br>**Dolly Zoom**: Dollyrate（往復/秒）/ Dollyphase / Dollydepth | **Pan**: Panrate / Panphase / Panamount<br>**Zoom**: Zoomrate / Zoomphase / Zoomamount<br>**Float**: Floatrate / Floatphase / Floatamount |
| ブロックの組の数 | 26 | 18 |

- 見出し（`Hdrstatic` / `Hdrorbit` …）は Header です。見出しとその下のパラメータは、そのモーションのときだけ有効になります
- 3D: Static では Distance が無効（Position に置く）。Fly-through は常に Look At を見るので Target / Focus OP が無効。それ以外は Target に合わせて Look At / Focus OP のどちらかが有効
- 有効 / 無効は `enableExpr`（式）で決めます。`enableExpr` と `enable` は Sequence の全ブロックで共有されるので、式はブロックの番号を書かず `me.curPar.sequenceBlock.par.Motion` のように評価中のブロックを見ます。拡張はメニューを変えるたびにパラメータを書き換えません
- **Static** は定点カメラです。3D は `Position`（XYZ。ワールド座標）に置かれ、注視点（Look At / Focus OP）を向きます。Rotation Strength と Effects の Shake は Static でも効きます
- **Rotation Strength** はロール（2D は rz）を一方向に足し続けます。角速度 = Strength × 30 度/秒。値を変えても角度は跳ばず、そこから速さだけ変わります。Control ページの Reset Rotation で、全カメラの積み上げた角度を 0 度へ戻せます（Reset Rotation Time 秒かけて Ease で。0 ならすぐ。戻している間も Rotation Strength の回転は続きます）
- **Rotation Offset**（度）はロールに足す固定の角度です（積み上げた角度 + Offset）。Reset Rotation は積み上げた分だけを戻すので、戻った先は Offset の角度です（カメラごとの角度の差が保たれる）
- **Phase**（度。360 = 1 周期）は周期のあるモーションの位相のオフセットです。同じ Speed のカメラどうしで、Orbit なら周回の位置、Fly-through / Dolly Zoom / Pan / Zoom なら往復のタイミングをずらせます（例: 2 台を 0 / 180 にすると Orbit で反対側を回る）。Float はノイズの時刻を Phase / 360 周期ぶんずらします
- Shake の揺れの大きさはカメラから注視点までの距離に比例します
- CORE_VERSION 10 で Rotation Offset と各モーションの Phase を足しました（Cam のブロックが 3D 22 → 26 組、2D 14 → 18 組）。前の版のモジュールは Export JSON → `rebuild=True` で setup → Import JSON で戻します（ファイルに無い Phase / Offset は 0 になります）。Import JSON はファイルに無いカメラの項目を既定値にします
- CORE_VERSION 9 で Impact ページの Reset Spin（Impreset / Impresettime / Impresetease）を廃止し、Control ページの Reset Rotation に統合しました（Rotation Strength の角度とインパクトの回転を同じ Time / Ease で一緒に戻す）。setup（`rebuild=False` でよい）が古いパラメータを消します。古いプリセットの Impresettime / Impresetease は読み込みで無視します
- CORE_VERSION 8 で FOV をカメラごとから Effects ページの共通の Fxfov へ移しました（3D の Cam のブロックが 23 → 22 組）。前の版のモジュールは Export JSON → `rebuild=True` で setup → Import JSON で戻します（Fxfov は 1 台目のカメラの FOV になります）
- CORE_VERSION 7 で廃止: Motionspeed / Motionamount（モーションごとの Speed / Amount に分けた）、Orbitspeed / Rollspeed（Orbit の Speed と Rotation Strength と効果が重なるため）、カメラごとの Shake / DOF（Effects ページへ）。前の版で作ったモジュールは setup が警告を出すので、Export JSON → `rebuild=True` で setup → Import JSON で値を戻してください（読み込みで次のように読み替えます）
  - 2D の Rotate モーションも廃止しました（Static + Rotation Strength と同じ効果）。Rotate のカメラは Static になり、回転数（Motion Speed × Motion Amount 回転/秒）を Rotation Strength に足します（1 回転/秒 = Strength 12）
  - Orbit の Speed = 前の Motion Speed × Motion Amount。それ以外のモーションの Speed / Amount = 前の Motion Speed / Motion Amount
  - Effects（effects が無いファイル）: Shake / DOF のそれぞれ、有効になっている最初のカメラ（無ければ 1 台目）の値

Preset（Export / Import JSON）: 式やバインドが入っているパラメータは、値ではなく `{"expr": "式"}` / `{"bind": "バインド先"}` で書き出し、読み込むと式 / バインドに戻ります。値で書かれた項目を読み込むと、そのパラメータは定数になります（Export モード = CHOP から書き込まれている値は、その時の値を定数として書きます）。

並び・セクション・見出し・ラベルは camrig_setup.py の `CAM_LAYOUT` / `PAGE_LAYOUT` で決めています（VISTA_SCENE/camera_rig で手直しした形式）。setup は実行のたびに、既存のパラメータにもラベル・セクション・並びを当て直します。ただし Sequence のブロックの中の並びは、作り直さないと変わりません（setup が警告を出します。`rebuild=True` で作り直し、値は Export / Import JSON で戻します）。

TD は Sequence のブロック番号ごとに定義（ラベル・メニューの項目・既定値・enableExpr）を覚えていて、同じ名前の Sequence を作り直しても、前にあった番号のブロックは古い定義で作られます。`rebuild=True` の setup は、前のブロック数まで増やして全ブロックの定義をブロック 0 に合わせてから、ブロック数を戻します（`refreshSeqTemplates`）。

出力: `out1` = 映像（TOP）、`out2` = 状態（CHOP）。チャンネル名の末尾に次元が付きます（3D と 2D の out2 を Merge しても重ならないように）。

| チャンネル | 中身 |
|---|---|
| cam / prev | 今 / 直前のカメラ（0 始まり、なし = -1） |
| blend / group / count / impact | ブレンドの進み 0〜1 / Active Group の番号 / カメラの台数 / インパクト 0〜1 |
| tx ty tz | 出力カメラの位置 |
| rx ry rz | 出力カメラの回転（度、-180〜180。ブレンドとインパクト込み。2D は rx / ry が常に 0） |
| theta / phi | 注視点から見たカメラの向き（度。Fly-through の Theta / Phi と同じ規約。2D は +Z から見るので常に 0 / 0） |
| speed | カメラの位置の速さ（単位/秒） |
| viewspeed（3D のみ） | 視線の角速度（度/秒） |

例: `cam3d` `tx3d` `rz3d` `theta3d` `speed2d`。

## プリセット（version 7）

```json
{"format": "camera_rig_preset", "version": 7, "dim": "3d",
 "cameras": [...], "groups": [...], "switch": {...}, "impact": {...}, "effects": {...}}
```

version 5 / 6 のファイルも読めます（カメラのブロックを今の形に読み替え、effects はカメラごとの Shake / DOF から作ります。FOV は 1 台目のカメラの FOV を Fxfov にします）。

3D / 2D が 1 つだった旧 camera_rig のファイル（version 4 以前）も読めます。そのモジュールの次元の部分だけを読みます（S3d* / S2d* → Sw*、I3d* / I2d* → Imp*）。

Export JSON: JSON File が既にあるときは、上書きしてよいかダイアログで確かめます（Cancel なら書き出しません）。
Import JSON: ファイルを検証したあと、今のパラメータ（カメラ・グループ・Switch / Impact / Effects）を置き換えてよいかダイアログで確かめます（Cancel なら何も変えません）。Merge JSON は今のカメラを書き換えないので確かめません。

Merge JSON（`Jsonmerge`）: ファイルのカメラを今のカメラの後ろに足します（Import JSON は置き換え）。

- 今のカメラ・Switch / Impact / Effects の設定は変えません
- グループは名前でまとめます。ファイルのグループのうち、今のグループに無い名前だけを後ろに足します（同じ名前のグループは 1 つ）。カメラの Group がどちらにも無い名前なら (none)
- 同じ名前のカメラがあってもそのまま足します（カメラ COMP・切り替え・Swap はブロックの番号で動くので、名前の重複は表示だけの問題です）
