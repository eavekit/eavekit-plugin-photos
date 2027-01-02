<img src="docs/banner.svg" width="100%" alt="照片识别：让照片自己报上名来">

# 照片识别

简体中文 | [English](README.en.md)

[![版本](https://img.shields.io/github/v/release/eavekit/eavekit-plugin-photos?label=%E7%89%88%E6%9C%AC)](https://github.com/eavekit/eavekit-plugin-photos/releases/latest)
[![测试](https://img.shields.io/github/actions/workflow/status/eavekit/eavekit-plugin-photos/check.yml?event=pull_request&label=%E6%B5%8B%E8%AF%95)](https://github.com/eavekit/eavekit-plugin-photos/actions/workflows/check.yml)
[![框架](https://img.shields.io/badge/dynamic/regex?url=https%3A%2F%2Fraw.githubusercontent.com%2Feavekit%2Feavekit-plugin-photos%2Fmain%2Fpyproject.toml&search=eavekit%3E%3D%28%5B0-9.%5D%2B%29&replace=%E2%89%A5%20$1&label=%E6%A1%86%E6%9E%B6&color=blue)](https://github.com/eavekit/eavekit/releases)
[![Python](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Feavekit%2Feavekit-plugin-photos%2Fmain%2Fpyproject.toml&label=Python)](https://www.python.org/downloads/)
[![许可证](https://img.shields.io/github/license/eavekit/eavekit-plugin-photos?label=%E8%AE%B8%E5%8F%AF%E8%AF%81)](LICENSE)

照片识别：认出文字、人脸和场景，按人、事件和地点归类。

> - **人脸模型 buffalo_l 仅限非商业用途。** 商业使用时需要更换模型，或关闭设置“人脸识别”。
> - **人脸特征属于敏感信息。** 提供给他人使用之前，需要告知会识别人脸，以及可以在 `/gallery/me` 选择不参与，见[人脸数据](#人脸数据)。站点没有 `people` 能力时本人无法选择，不要提供给他人使用。

## 做什么

- 识别照片中的文字、人脸和场景，将同一个人的脸归为一组，命名后可以按人物查找照片。
- 按拍摄时间将照片归入事件，按 GPS 归入地点。
- 识别可以交给有显卡的电脑，也可以在本机进行，模型不在网站进程中运行。没有可用的识别设备时，仍可归入事件和地点，也可以浏览和整理照片。
- 界面支持简体中文和英文。

不支持：现成的页面、存储照片（照片存放在网盘或站点中）、将照片发送给外部服务。

`examples/site.py` 和 `examples/site.html` 是可以直接运行的例子，只需提供一个照片文件夹，运行方法见文件开头。

## 安装和开关

```bash
pip install vendor/*.whl
pip install 'eavekit-photos[pinyin]'   # 安装包从 Releases 下载
```

停用：临时停用识别时，关闭设置 `gallery_faces` 和 `gallery_scene`，已识别的结果保留。完全停用时，从清单中移除插件，然后重启。

### 使用网盘中的照片

安装了网盘时无需提供参数，照片即网盘中的图片，查看权限与网盘一致：

```python
kit = Kit(Site(), [DrivePlugin(), PhotosPlugin()])
```

网盘中已有的照片由定时任务登记，每次 200 张。识别出的文字、地点、事件和场景存回网盘，在网盘中也可以搜索到；人名只有拥有 `gallery:people` 的用户可以在图集中搜索。

### 使用其他位置的照片

站点继承 `Library`，说明照片的存放位置和查看权限：

```python
class Folder(Library):
    model = Pic                                  # 自己的 ORM 类，需要有整数 id 和可以为空的 taken_at

    def visible(self, db, user, stmt):           # 只保留该用户有权查看的照片，权限完全由它决定
        return stmt.where(Pic.owner == user.id)

photos = PhotosPlugin(Folder())
kit = Kit(Site(), [photos])
```

`PhotosPlugin` 的参数均为可选，不提供 `library` 时使用网盘。`faces_dir` 用于修改人脸小图的存放目录，`signer` 用于为小图地址设置固定的签名密钥。

`Library` 只需要提供上面两项，其余都有默认实现，说明见 `eavekit_photos/library.py`：

| 函数 | 默认行为 |
|---|---|
| `alive` | 表中的照片都视为存在。有回收站的站点需要编写 |
| `show`、`cover` | 只返回编号和拍摄时间，图片地址由页面拼接 |
| `gps` | 不自动归入地点 |
| `shows_gps` | 向所有可以查看图集的用户返回坐标 |
| `search` | 搜索人名、地点、事件和场景，支持拼音 |
| `labels_changed` | 不执行操作。需要在站点自己的检索中搜索照片时，在此保存标签 |
| `save_text` | 丢弃识别出的文字 |
| `queue` | 不排队，自行调用 `todo` 获取任务 |
| `person_more`、`event_more` | 没有站点自己的资料 |

照片发生变化时通知插件。这些函数都不提交事务，由调用方提交：

| 时机 | 调用 | 对应的事件 |
|---|---|---|
| 照片可以使用，或需要重新识别 | `photos.album.added(db, 照片)` | `file.derived` |
| 照片内容被替换 | `photos.album.replaced(db, 照片)` | `file.replaced` |
| 永久删除之前 | `photos.album.forget(db, 编号)` | `file.purged` |

安装了会发送这些事件的网盘插件时，无需自行调用。

时间需要包含时区。SQLite 不保存时区，写入之前需要先转换为 UTC。日期按北京时间计算。

### 识别方式

| 种类 | 模型 | 大小（约） |
|---|---|---|
| `ocr` 文字 | RapidOCR，内置中文 | 几十 MB |
| `faces` 人脸 | InsightFace buffalo_l，**仅限非商业用途** | 280 MB |
| `scene` 场景标签 | Chinese-CLIP | 750 MB |

有三种识别方式，选择其中一种：

1. **在本机识别**。运行 `pip install 'eavekit-photos[local]'`，使用 `local.Recognizer`：

   ```python
   look = Recognizer("models")
   for pic in photos.todo(db, "faces"):
       of = pic.sha256                       # 没有这一列时不用提供
       photos.save(db, "faces", pic, look.run("faces", 照片路径), of)   # 网盘中的照片：kit.service("files.photos").path(db, pic)
       db.commit()
   ```

   没有显卡也可以运行，但速度较慢。没有安装这些依赖时不影响网站启动，`look.missing(种类)` 返回缺少的内容。
2. **由显卡节点识别**。在 `queue` 中加入任务队列，由节点领取。`photos.params(种类)` 返回需要传给节点的参数，结果交给 `photos.save`。
3. **自行实现**。按下面的格式生成结果，交给 `photos.save`。

结果的格式：

| 种类 | 内容 |
|---|---|
| `ocr` | `{"text": 文字, "engine": 名字, "seconds": 用时}` |
| `faces` | `{"faces": [{"embedding", "box", "kps", "score", "size", "thumb"}]}`。`embedding` 为 512 个 float32 的 base64，更换模型后与旧数据无法比较，需要全部重新识别。`box` 为左上右下，`kps` 为五个关键点，都是相对原图的比例。`size` 为人脸的像素大小，`thumb` 为 JPEG 小图的 base64 |
| `scene` | `{"tags": [{"label": 标签, "score": 概率}]}` |

**与检索插件一起使用**：语义搜索图片和场景标签默认使用同一个模型，`LocalEmbedder(look.share(Models()))` 让两者共用一份，避免在显存中重复加载。`Models` 在 `eavekit_search.models` 中。

### 人脸数据

- 人脸特征和小图只保存在站点自己的数据库和目录中，插件不会发送给任何外部服务。在本机识别时照片不会离开这台电脑，只有首次使用时会下载模型。
- 人物可以关联到账号，本人在 `/gallery/me` 查看、解除关联，或选择不参与。选择不参与后，删除已关联到本人的人脸特征。
  - 照片使用网盘时，站点的 `Host` 提供 `people` 能力即可，无需编写代码。
  - 自行编写 `Library` 时，将 `accounts` 设为 `True`，编写 `opted_out` 和 `set_opted_out`，`Host` 也需要提供 `people`。
- 此时增加三个接口，登录后即可使用：`GET /gallery/me` 返回关联到本人的人物，`POST /gallery/me/unbind/{person_id}` 解除一个关联，`POST /gallery/me/opt-out` 选择不参与或恢复参与。
- **“不参与”的范围**，页面上需要如实告知本人，接口返回的 `note` 就是显示给本人的说明：
  - 删除的是**已关联到本人账号**的人物，包括人脸特征和小图。被分到其他组的、标记为“不是这个人”的，以及管理员已解除关联的，都不包括在内，需要联系管理照片的人处理。
  - 之后的照片仍会计算人脸特征，并归入未命名的组，不能再关联到本人的账号，但拥有 `gallery:edit` 和 `gallery:people` 的用户仍可以手动命名。
  - 之前的数据库备份中仍保留数据，直到备份过期。
  - 不需要识别任何人脸时，关闭设置“人脸识别”。
- 站点决定所有人都参与时，在自己的 `Library` 中设置 `may_opt_out = False`，此时没有“不参与”接口，`GET /gallery/me` 返回的 `may_opt_out` 为假，页面据此隐藏按钮。之前选择的不参与仍然有效。采用这种方式时，必须事先告知每个人会识别人脸。
- 管理照片的人可以通过接口删除人物，见[接口](#接口)。之后的新照片中，该人物仍会被识别为未命名的组。
- `photos.album.drop_account(db, 账号编号)` 删除一个账号的人脸数据，在停用账号时使用。
- `<img>` 无法携带登录信息，因此人脸小图的接口无需登录，通过地址中一两个小时内有效的签名验证。签名密钥默认每次启动时更换，重启后已打开的页面需要刷新。站点有 `vault` 能力时不受影响，没有时可以传入 `signer=Signer(固定的钥匙)`。

### 定时任务和事件

- 定时任务“照片归入事件”每 2 分钟运行一次。站点需要定时调用 `kit.run_tasks`，否则照片不会自动归入事件。
- 监听 `file.derived`、`file.replaced`、`file.purged` 三个事件，由网盘等管理文件的插件发送。

### 前端

安装包为 `eavekit-photos-web`，只包含逻辑，需要 Vue 3.5，不包含页面和样式。`host.api` 需要提供 `get`、`post`、`patch`、`del`，出错时抛出异常。也可以不使用它，直接调用 `/gallery` 下的接口。

| 函数 | 提供的功能 |
|---|---|
| `usePhotoPages(host, () => 条件)` | 分页列出照片，支持按人物、事件、地点和关键词筛选 |
| `usePerson(host, () => 编号)` | 人物、相关的人物和事件、可能是同一个人的组，重命名、合并、移出分错的人脸 |
| `useEvent(host, () => 编号)` | 事件和相关材料，修改标题、移出照片、合并、解散 |
| `usePlace(host, () => 编号)` | 地点，重命名 |

### 尚未验证

- 人脸模型仅限非商业用途，商业使用时需要更换模型，没有测试过其他模型。
- 没有测试过更换人脸模型后全部重新识别的过程。
- 没有测试过照片达到几万张以上时的人物归类速度。

## 依赖

没有必须安装的插件。

- 需要框架 0.1.32 以上。没有提供 `library` 时，需要网盘 0.1.2 以上。
- 站点的 `Host`：没有传入 `faces_dir` 时需要 `storage` 能力，用于存放人脸小图；`Library.accounts` 为真时需要 `people`，用于按编号查找用户。
- 可选：在本机识别时运行 `pip install 'eavekit-photos[local]'`，未安装时不影响启动。由节点识别时，站点需要有自己的任务队列。
- 可选：`vault` 能力，用于为人脸小图的地址签名。
- `local/` 中的三个识别文件和 `fetch.py` 不引用其他模块，节点程序可以直接复制使用。

## 设置

| 键 | 名称 | 默认 | 说明 |
|---|---|---|---|
| `gallery_faces` | 人脸识别 | 开 | 关闭后不再识别人脸 |
| `gallery_scene` | 场景标签 | 开 | 关闭后不再添加场景标签 |
| `face_threshold` | 同一人相似度阈值 | 0.45 | 达到该值时视为同一个人，调高后分组更细，误合并更少 |
| `face_min_size` | 最小人脸 | 40 | 单位像素。小于该值的人脸不单独创建人物，但可以归入已有的人物 |
| `event_gap_hours` | 事件间隔 | 4 | 单位小时，间隔不超过该值的照片归入同一个事件 |
| `place_radius_m` | 地点半径 | 500 | 单位米，距离不超过该值的照片归入同一个地点 |
| `scene_labels` | 场景标签表 | 空 | 多个用逗号分隔，留空则使用内置的标签 |

## 权限

| 键 | 能做什么 | 建议给谁 |
|---|---|---|
| `gallery:view` | 查看照片墙、事件和地点 | 所有成员 |
| `gallery:edit` | 整理照片：重命名、合并、移动、解散 | 整理照片的人 |
| `gallery:people` | 查看人物和人脸。没有该权限时无法看到人名，也无法按人物查找 | 普通成员，不授予访客 |

- 可以查看哪些照片由 `Library.visible` 决定，不受上述权限控制。事件、地点和人物同样遵循该规则：其中没有可以查看的照片时，视为不存在；有一部分无法查看时，时间、地点、数量和自动标题只按可以查看的照片计算，也不能整个解散或合并。
- 手动给事件指定的地点，只对可以打开该地点的用户显示：其中有可以查看的照片，或者还没有照片。
- 重命名人物时，只出现在无权查看的照片中的同名人物视为不存在，因此可能有同名的人物，可以合并。
- 手动填写的标题和说明，对所有可以查看该事件的人可见，不要写入不应公开的信息。
- 拍摄位置和地点坐标由 `Library.shows_gps` 决定，使用网盘时只提供给拥有 `files:download` 的用户。

## 接口

| 接口 | 谁能调 | 做什么 |
|---|---|---|
| `GET /gallery/summary` | `gallery:view` | 返回各类数量，没有 `gallery:people` 时不包含人物 |
| `GET /gallery/photos` | `gallery:view` | 列出照片，支持按人物、事件、地点、关键词和文件夹筛选。按人物筛选需要 `gallery:people` |
| `GET /gallery/photos/{file_id}` | `gallery:view` | 返回一张照片的事件、地点和标签，拥有 `gallery:people` 时增加每张人脸对应的人物 |
| `POST /gallery/photos/place` | `gallery:view`、`gallery:edit` | 为照片指定或清除地点 |
| `GET /gallery/people` | `gallery:view`、`gallery:people` | 列出人物，已命名的在前 |
| `GET /gallery/people/{person_id}` | `gallery:view`、`gallery:people` | 返回一个人物和其人脸，`review` 为真时先列出最可能分错的 |
| `GET /gallery/people/{person_id}/similar` | `gallery:view`、`gallery:people` | 返回最相似的其他人物，用于建议合并 |
| `GET /gallery/people/{person_id}/related` | `gallery:view`、`gallery:people` | 返回参加过的事件、去过的地点和经常一起出现的人物 |
| `PATCH /gallery/people/{person_id}` | `gallery:people`、`gallery:edit` | 修改名称、备注和封面，隐藏，关联到账号 |
| `DELETE /gallery/people/{person_id}` | `gallery:view`、`gallery:people`、`gallery:edit` | 删除人物及其人脸特征和小图，照片不变，无法恢复。其中有自己无权查看的照片时不允许删除。需要通过 `step_up` 验证，站点没有该能力时不提供此接口 |
| `POST /gallery/people/{person_id}/merge` | `gallery:people`、`gallery:edit` | 合并到另一个人物 |
| `POST /gallery/faces/{face_id}` | `gallery:people`、`gallery:edit` | 将一张人脸移到其他人物，或新建人物 |
| `GET /gallery/faces/{face_id}/thumb` | 公开，凭地址中短期有效的签名 | 返回人脸小图 |
| `GET /gallery/events` | `gallery:view` | 列出事件，支持按关键词、地点和年份筛选 |
| `GET /gallery/events/{event_id}` | `gallery:view` | 返回一个事件，拥有 `gallery:people` 时包含出现的人物 |
| `GET /gallery/events/{event_id}/related` | `gallery:view` | 返回相关的材料，由站点提供 |
| `POST /gallery/events` | `gallery:view`、`gallery:edit` | 手动创建事件，可以同时放入照片 |
| `PATCH /gallery/events/{event_id}` | `gallery:view`、`gallery:edit` | 修改标题、说明、地点、项目和关联文件 |
| `POST /gallery/events/{event_id}/photos` | `gallery:view`、`gallery:edit` | 放入或移出照片 |
| `POST /gallery/events/{event_id}/merge` | `gallery:view`、`gallery:edit` | 合并到另一个事件 |
| `DELETE /gallery/events/{event_id}` | `gallery:view`、`gallery:edit` | 解散事件，照片保留，不会再次自动归入 |
| `GET /gallery/places` | `gallery:view` | 列出地点 |
| `GET /gallery/places/{place_id}` | `gallery:view` | 返回在该地点的事件，拥有 `gallery:people` 时包含出现过的人物 |
| `POST /gallery/places` | `gallery:view`、`gallery:edit` | 手动创建地点 |
| `PATCH /gallery/places/{place_id}` | `gallery:view`、`gallery:edit` | 修改名称、备注、范围和坐标 |
| `POST /gallery/places/{place_id}/merge` | `gallery:view`、`gallery:edit` | 合并到另一个地点 |

## 数据表

| 表 | 存什么 | 有没有个人信息 |
|---|---|---|
| `gallery_people` | 人物，即视为同一个人的一组人脸，可以命名和关联到账号。沿用拆分之前的表 | 有，人名和账号 |
| `gallery_faces` | 每张人脸的位置、特征和所属人物。沿用拆分之前的表 | 有，人脸特征，属于敏感信息 |
| `gallery_places` | 地点的名称、坐标和范围。沿用拆分之前的表 | 有，精确坐标 |
| `gallery_events` | 事件的标题、起止时间和地点。沿用拆分之前的表 | 有，整理人 |
| `gallery_opt_outs` | 选择不参与人脸识别的账号，只在照片使用网盘时有内容。沿用同样的开头 | 有，账号编号 |
| `gallery_photos` | 每张照片所属的事件和地点，以及识别进度。沿用拆分之前的表 | 有，照片中识别出的内容 |

- 数据表由框架创建。表名没有以插件名开头，因为拆分之前已经存在。
- 照片、账号和项目只保存编号。站点删除照片时需要调用 `forget`，否则会留下没有对应照片的人脸。
- 人脸小图存放在 `faces_dir` 或 `data_dir` 指定的目录中，重新识别后可以再次生成。人物名称、合并和手动整理的结果只保存在数据库中，需要备份。

## 停用和移除

- **停用**：图集和人物的接口不再可用，照片不受影响，六张表和人脸小图保留。停用期间新增的照片没有登记，重新安装后需要逐张调用 `added`；停用期间永久删除的照片需要调用 `forget`，否则会留下没有对应照片的人脸。
- **停用不会删除人脸数据**。不再使用时，需要按下一条删除。
- **移除**：删除六张 `gallery_` 开头的表，先删除 `gallery_photos` 和 `gallery_faces`，再删除 `gallery_events`、`gallery_people`、`gallery_places` 和 `gallery_opt_outs`，最后删除人脸小图的目录。人名和整理结果无法恢复，重新识别只能得到未命名的分组。

## 升级记录

### 0.3.3

各版本的更新内容、升级方法和能否回退，见 [CHANGELOG.md](CHANGELOG.md)。

## 开发

```bash
pip install vendor/*.whl
pip install --find-links vendor -e '.[dev]'
pytest && (cd web && node --test)
```

## 许可证

[Apache-2.0](LICENSE)
