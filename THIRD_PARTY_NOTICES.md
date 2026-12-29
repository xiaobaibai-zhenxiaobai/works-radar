# 第三方说明

作品雷达的原创代码适用根目录 [MIT 许可](LICENSE)。以下列出设计参考、可选运行组件与来源。仓库不打包浏览器、FFmpeg、模型、真实作品或第三方账号资料。

## 设计参考

- [VideoGetTool](https://github.com/Cwentor/VideoGetTool) 的作者订阅思路与 [DouYin-Collector](https://github.com/lzz2197685543-cyber/DouYin-Collector) 的清单导出思路。这里使用独立实现，不要求安装这些项目。
- [video-to-text](https://github.com/jiawood2006/video-to-text) 的公开作品分享页和本地转写处理方式是实现参考。保留其 [MIT 许可与版权声明](deploy/LICENSE-video-to-text.txt)。

## 可选运行组件

| 组件 | 用途及上游 |
| --- | --- |
| Playwright Core | [浏览器自动化](https://github.com/microsoft/playwright)，Apache-2.0。按 npm 锁文件独立安装 |
| Chrome 或 Chromium | 由部署者自行安装并依据所选发行版条款使用 |
| FFmpeg / ffprobe | [媒体检查与音轨解码](https://ffmpeg.org/legal.html)。具体许可取决于发行版的构建选项 |
| NumPy 和 sherpa-onnx | [NumPy](https://github.com/numpy/numpy) 与 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 用于本机 CPU 推理，依赖项各有许可 |
| SenseVoiceSmall | [上游模型说明及许可](https://huggingface.co/FunAudioLLM/SenseVoiceSmall) 标注 FunASR Model License v1.1。可选安装脚本使用 [sherpa-onnx 提供的 int8 包](https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html)，保留随包 LICENSE |

使用模型前请查看对应版本的完整授权范围，尤其是商业使用与再分发。本仓库的 MIT 许可不涵盖外部模型、平台内容或他人的作品。
