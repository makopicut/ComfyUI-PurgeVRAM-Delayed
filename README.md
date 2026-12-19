# ComfyUI-PurgeVRAM-Delayed

[English](#english) | [日本語](#japanese)

A queue-aware VRAM/RAM purge custom node for **ComfyUI** that keeps models loaded during batch runs and automatically frees memory after a specified delay once the queue is empty.

---

<a id="english"></a>
## English

- **Ideal Use Cases**:
  - **Coexistence with Local LLMs (e.g., Open WebUI + Ollama)**: Automatically frees VRAM a few seconds after image generation finishes, allowing Ollama/LLMs to immediately utilize full VRAM for the next chat response without OOM errors or slow CPU offloading.
  - **Multi-Image Batch Requests**: Keeps models loaded in VRAM while processing consecutive API requests (such as generating multiple images via Open WebUI), preventing repetitive model reloads between each image.
  - **Fast Switching via RAM Offload**: On high-RAM systems (64GB–128GB+), using `Offload to RAM` lets you yield VRAM to other GPU tasks while keeping models cached in system memory for a 1–2 second reload on the next prompt.

- **Features & Modes**: Queue-aware delayed execution, 3-stage memory management (`purge_mode`: Full Purge, Offload to RAM, OFF), and UI toast notifications / pass-through design.
- **Purge Modes**:

| Mode | What it does | Next generation |
| --- | --- | --- |
| `Full Purge (VRAM + RAM)` | Unloads all models and clears the execution cache | Models are loaded again and all nodes re-run |
| `Offload to RAM (Keep in RAM)` | Unloads models from VRAM and keeps the execution cache | Faster reload from the RAM cache |
| `OFF (Cache Only / Keep in VRAM)` | Releases only unused VRAM cache | Models stay in VRAM |

- **How It Works**: This node never unloads models from the timer thread or while a prompt is running. It sends a request to ComfyUI's prompt worker (the same mechanism as the `/free` API), and the worker unloads once no prompt is running. With `delay_seconds = 0`, the request is sent right away and handled as soon as the current prompt finishes (and any queued prompts after it).
- **Dynamic VRAM**: With ComfyUI's Dynamic VRAM, `Offload to RAM` frees only VRAM and keeps the models loaded with their weights in RAM, so the next prompt does not read them from disk again. To do this, the node wraps ComfyUI's `unload_all_models()` and uses ComfyUI internals (`ModelPatcherDynamic.partially_unload`). It only changes the unload that this node requests in `Offload to RAM` mode. `Full Purge`, the `/free` API and other callers keep ComfyUI's default behaviour. If a ComfyUI update changes these internals, the node prints a warning and falls back to ComfyUI's default unload (models are then read from disk again). Tested with ComfyUI v0.49.3 and comfy-aimdo 0.6.2.
- **Notes**: For Full Purge or Offload, the toast notification means the purge was *requested*. Because this node runs on every execution, nodes connected after it also re-run every time, so placing it at the end of the workflow is recommended.
- **Installation**: Clone the repository (`git clone https://github.com/makopicut/ComfyUI-PurgeVRAM-Delayed.git`) into `ComfyUI/custom_nodes` and restart ComfyUI.
- **Node Parameters**: `anything` (pass-through), `delay_seconds` (default 3.0s), `purge_mode`, and `notify_ui`.
- **Troubleshooting**: Use `--ipc=host` in Docker/Podman environments. From v1.1.0, `--disable-dynamic-vram` is no longer needed to keep models in RAM with `Offload to RAM`.
- **Switching between workflows (Dynamic VRAM)**: By default, ComfyUI's RAM pressure cache releases the models of workflows that are not running as soon as another workflow starts (the default inactive-cache/pin threshold of `--cache-ram` is 100% of system RAM). To keep the models of several workflows in RAM, set the second value of `--cache-ram`, for example `--cache-ram 10 40`: inactive models stay in RAM until available RAM falls below 40 GB.

---

<a id="japanese"></a>
## 日本語

- **主なユースケース（活用例）**:
  - **ローカルLLMとの共存（Open WebUI + Ollama など）**: 画像生成の完了から数秒後に自動でVRAMを解放するため、直後のチャット応答でOllamaなどのLLMがVRAM不足（CPUオフロードによる低速化）に陥るのを防ぎます。
  - **複数枚の連続生成（バッチ・API連携）**: Open WebUIなどから「複数枚の画像生成」をリクエストした際も、キューが残っている間はモデルをVRAMに保持し続けるため、1枚ごとの無駄な再読み込みが発生しません。
  - **大容量RAMを活かした高速スイッチング**: 64GB〜128GB以上のメインメモリ環境で `Offload to RAM` を使用することで、他のGPU作業へVRAMを即座に明け渡しつつ、次回の画像生成時はRAMキャッシュから1〜2秒で高速復帰できます。

- **解放モード**:

| モード | 動作 | 次回の生成 |
| --- | --- | --- |
| `Full Purge (VRAM + RAM)` | 全モデルをアンロードし、実行キャッシュも破棄 | モデルを読み込み直し、全ノードを再実行 |
| `Offload to RAM (Keep in RAM)` | モデルを VRAM からアンロードし、実行キャッシュは保持 | RAM キャッシュから高速に復帰 |
| `OFF (Cache Only / Keep in VRAM)` | 未使用の VRAM キャッシュのみ解放 | モデルは VRAM に残る |

- **仕組み**: タイマースレッドからも、プロンプトの実行中にも、直接アンロードしません。ComfyUI のプロンプトワーカーに解放を依頼し（`/free` API と同じ仕組み）、実行中のプロンプトが無くなった時点でワーカーがアンロードします。`delay_seconds = 0` の場合はすぐに依頼を出し、実行中のプロンプト（とその後ろに並んだプロンプト）が終わった時点で解放されます。
- **Dynamic VRAM**: ComfyUI の Dynamic VRAM が有効な場合、`Offload to RAM` は VRAM だけを解放し、モデルは重みを RAM に残したまま読み込み済みとして保持します。次の生成でディスクから読み直すことはありません。このため、ノードは ComfyUI の `unload_all_models()` を包み、ComfyUI 内部の処理（`ModelPatcherDynamic.partially_unload`）を使っています。変わるのは、このノードが `Offload to RAM` で依頼した解放だけです。`Full Purge`、`/free` API、その他の呼び出しは ComfyUI 標準の動作のままです。ComfyUI の更新で内部の処理が変わった場合は、警告を出して ComfyUI 標準の解放に戻ります（その場合、次の生成でモデルをディスクから読み直します）。動作確認環境は ComfyUI v0.49.3 / comfy-aimdo 0.6.2 です。
- **注意点**: Full Purge / Offload では、トースト通知は解放を「依頼した」ことを示します。このノードは毎回実行されるため、後ろにつないだノードも毎回再実行されます。ワークフローの末端に置くのがおすすめです。
- **主な特徴・モード**: キュー監視型ディレイ実行、3段階のメモリ解放モード（Full Purge / Offload to RAM / OFF）、UIトースト通知・パススルー設計。
- **インストール方法**: `ComfyUI/custom_nodes` 内でリポジトリをクローン (`git clone https://github.com/makopicut/ComfyUI-PurgeVRAM-Delayed.git`) し、ComfyUIを再起動。
- **ノードパラメータ**: `anything`（パススルー）、`delay_seconds`（初期値3.0秒）、`purge_mode`、`notify_ui`。
- **トラブルシューティング**: Docker/Podman環境では `--ipc=host` の使用を推奨。v1.1.0 からは、`Offload to RAM` でモデルを RAM に残すために `--disable-dynamic-vram` を付ける必要はありません。
- **ワークフローを切り替えて使う場合（Dynamic VRAM）**: ComfyUI の RAM プレッシャーキャッシュは、既定では別のワークフローが始まった時点で、実行していないワークフローのモデルを解放します（`--cache-ram` の inactive キャッシュ／pin の閾値の既定値がシステム RAM の 100% のため）。複数のワークフローのモデルを RAM に残すには、`--cache-ram` の 2 つ目の値を指定します。例：`--cache-ram 10 40` なら、使用可能な RAM が 40 GB を下回るまで、実行していないモデルも RAM に残ります。

---

## Changelog

### 1.1.0
- With Dynamic VRAM, `Offload to RAM` now frees only VRAM and keeps models loaded with their weights in RAM, so the next prompt no longer reads them from disk. `--disable-dynamic-vram` is no longer needed for this.
- `delay_seconds = 0` no longer unloads during the running prompt. The purge is requested and handled after the current prompt finishes.

### 1.1.0（日本語）
- Dynamic VRAM が有効でも、`Offload to RAM` は VRAM だけを解放し、モデルの重みを RAM に残すようになりました。次の生成でディスクから読み直さなくなります。このために `--disable-dynamic-vram` を付ける必要はなくなりました。
- `delay_seconds = 0` でも、実行中のプロンプト内ではアンロードしなくなりました。解放を依頼し、実行中のプロンプトが終わった後に解放します。

### 1.0.1
- Fixed a crash (`Cannot set version_counter for inference tensor`) caused by a race between the delayed purge and prompt execution. Updating is recommended.
- `Full Purge` now also clears the execution cache.
- Delayed purge notifications now report that a purge was requested.

### 1.0.1（日本語）
- 遅延解放とジョブ実行の競合でクラッシュする問題（`Cannot set version_counter for inference tensor`）を修正しました。更新を推奨します。
- `Full Purge` で実行キャッシュも破棄するようになりました。
- 遅延解放の通知は「解放を依頼した」という内容になりました。

---

## License
MIT License
