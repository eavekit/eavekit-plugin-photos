<img src="docs/banner.svg" width="100%" alt="照片识别：让照片自己报上名来">

# 照片识别

照片自己归好类：谁在里面、哪一次活动、在哪里拍的。识别可以全在自己的电脑上做。

> - **人脸模型 buffalo_l 只许非商业用途。** 商用要换模型，或者把设置「人脸识别」关上。
> - **人脸特征是敏感信息。** 给别人用之前，先告诉他们会认脸，也告诉他们可以在 `/gallery/me` 选择不参与，见「人脸数据」。站点没有 `people` 能力时本人选不了，就不要给别人用。

## 做什么

认出照片里的文字、人脸和场景，把同一个人的脸归到一起，起了名字就能按人找照片。照片还会按拍摄时间归成事件，按 GPS 归到地点。

识别要用的模型不在网站里跑，可以交给有显卡的电脑，也可以在本机算。没有能识别的机器时，归事件、归地点、浏览和整理照常。

不做的：不带现成的页面；不存照片，照片在网盘或站点自己那里；不把照片发给外面的服务。

`examples/site.py` 和 `examples/site.html` 是能直接跑的例子，给一个照片文件夹就行，开头写了怎么跑。

## 安装和开关

```bash
pip install vendor/*.whl
pip install 'eavekit-photos[pinyin]'   # 安装包从 Releases 下载
```

**装了网盘的**，参数都不用给，照片就是网盘里的图片，谁看得到跟网盘一样：

```python
kit = Kit(Site(), [DrivePlugin(), PhotosPlugin()])
```

以前就在网盘里的，定时任务每次登记 200 张。识别出的文字、地点、事件和场景存回网盘，在网盘里也搜得到；人名只有有 `gallery:people` 的人在图集里能搜。

**照片在别处的**，照片存在哪、谁看得到，由站点继承 `Library` 告诉插件：

```python
class Folder(Library):
    model = Pic                                  # 自己的 ORM 类，要有整数 id 和可空的 taken_at

    def visible(self, db, user, stmt):           # 只留这个人看得到的照片，权限全靠它
        return stmt.where(Pic.owner == user.id)

photos = PhotosPlugin(Folder())
kit = Kit(Site(), [photos])
```

`PhotosPlugin` 的参数都可以不给，`library` 不给就用网盘。另外 `faces_dir` 换掉放人脸小图的目录，`signer` 给小图地址换一把固定的签名钥匙。

`Library` 必须写的就这两个。其余都有默认做法，要改哪个写哪个，说明在 `eavekit_photos/library.py`：

| 函数 | 不写时 |
|---|---|
| `alive` | 表里的照片都算还在。有回收站的站点要写 |
| `show`、`cover` | 只给编号和拍摄时间，图片地址由页面自己拼 |
| `gps` | 不自动归地点 |
| `shows_gps` | 坐标给所有能看图集的人 |
| `search` | 在人名、地点、事件、场景里找，支持拼音 |
| `labels_changed` | 不做事。想在站点自己的检索里搜到照片，在这里存标签 |
| `save_text` | 识别出的文字丢掉 |
| `queue` | 不排队，自己调 `todo` 找活 |
| `person_more`、`event_more` | 没有站点自己的资料 |

照片有变化时告诉插件，都不提交，由调用方提交：

| 什么时候 | 调用 | 对应的事件 |
|---|---|---|
| 照片能用了，或要重新识别 | `photos.album.added(db, 照片)` | `file.derived` |
| 换成了另一份内容 | `photos.album.replaced(db, 照片)` | `file.replaced` |
| 彻底删除之前 | `photos.album.forget(db, 编号)` | `file.purged` |

装了会发这几个事件的网盘插件就不用自己调。

时间要带时区，SQLite 不存时区，写进去之前先换成 UTC。日期按北京时间算。

临时关掉识别：把设置 `gallery_faces`、`gallery_scene` 关上，已经认出来的留着。整个不用就从清单里去掉。

## 依赖

- 站点的 `Host`：不传 `faces_dir` 时要有 `storage` 能力，放人脸小图；`Library.accounts` 为真时要有 `people`，按编号查人。
- 框架 0.1.23 以上。没给 `library` 的，要网盘 0.1.2 以上。
- 在本机识别要 `pip install 'eavekit-photos[local]'`，不装也能启动。交给节点识别的，站点要自己有任务队列。
- 有 `vault` 能力时用它给人脸小图的地址签名。
- `local/` 里的三个识别文件和 `fetch.py` 不引用别的模块，节点程序可以整份抄过去用。

## 识别

| 种类 | 模型 | 约多大 |
|---|---|---|
| `ocr` 文字 | RapidOCR，自带中文 | 几十 MB |
| `faces` 人脸 | InsightFace buffalo_l，**只许非商业用途** | 280 MB |
| `scene` 场景标签 | Chinese-CLIP | 750 MB |

谁来算有三种办法，选一种：

1. **在本机算**。`pip install 'eavekit-photos[local]'`，用 `local.Recognizer`：

   ```python
   look = Recognizer("models")
   for pic in photos.todo(db, "faces"):
       of = pic.sha256                       # 没有这一列的不用给
       photos.save(db, "faces", pic, look.run("faces", 照片路径), of)   # 网盘的照片：kit.service("files.photos").path(db, pic)
       db.commit()
   ```

   没有显卡也能跑，只是慢。不装这些依赖不影响网站启动，`look.missing(种类)` 说得出缺什么。
2. **交给显卡节点**。`queue` 里排进任务队列，节点领走，`photos.params(种类)` 是要带给节点的参数，交回的结果给 `photos.save`。
3. **自己写**。算出下面格式的结果，交给 `photos.save` 就行。

结果的格式：

| 种类 | 内容 |
|---|---|
| `ocr` | `{"text": 文字, "engine": 名字, "seconds": 用时}` |
| `faces` | `{"faces": [{"embedding", "box", "kps", "score", "size", "thumb"}]}`。`embedding` 是 512 个 float32 的 base64，换模型后和老的不能比，要全部重新识别。`box` 是左上右下，`kps` 是五个关键点，都是相对原图的比例。`size` 是脸的像素大小，`thumb` 是 JPEG 小图的 base64 |
| `scene` | `{"tags": [{"label": 标签, "score": 概率}]}` |

**和检索插件一起用**：按意思搜图片和场景标签默认是同一个模型，`LocalEmbedder(look.share(Models()))` 让两边共用一份，显存里不放两份。`Models` 在 `eavekit_search.models`。

## 设置

| 键 | 名字 | 默认 | 说明 |
|---|---|---|---|
| `gallery_faces` | 人脸识别 | 开 | 关掉就不再认人脸 |
| `gallery_scene` | 场景标签 | 开 | 关掉就不再打场景标签 |
| `face_threshold` | 同一人相似度阈值 | 0.45 | 多像才算同一个人，调高分得更细，更少误合并 |
| `face_min_size` | 最小人脸 | 40 | 比这个像素数小的脸不单独开新人物，但能归到已有的人 |
| `event_gap_hours` | 事件间隔 | 4 | 相隔不超过这么多小时算同一次活动 |
| `place_radius_m` | 地点半径 | 500 | 相距不超过这么多米算同一个地点 |
| `scene_labels` | 场景标签表 | 空 | 场景标签表，逗号隔开，空着用自带的一组 |

## 权限

| 键 | 能做什么 | 建议给谁 |
|---|---|---|
| `gallery:view` | 看照片墙、事件、地点 | 所有成员 |
| `gallery:edit` | 整理：改名、合并、移动、解散 | 整理照片的人 |
| `gallery:people` | 看人物和人脸。没有它看不到人名，也不能按人找 | 普通成员，不给访客 |

看得到哪些照片另由 `Library.visible` 决定，权限点管不到。事件、地点和人物也跟着它：里面没有看得到的照片就当不存在；有一部分看不到的，时间、地点、张数和自动标题只按看得到的算，也不能整个解散或合并。人写的标题和说明，看得到这次事件的人都能看，别把不该说的写进去。

拍摄位置和地点的坐标由 `Library.shows_gps` 决定，用网盘的只给有 `files:download` 的人。

## 接口

| 接口 | 谁能调 | 做什么 |
|---|---|---|
| `GET /gallery/summary` | `gallery:view` | 各类有多少，没有 `gallery:people` 时不含人物 |
| `GET /gallery/photos` | `gallery:view` | 照片墙，能按人、事件、地点、关键词、文件夹筛。按人筛要有 `gallery:people` |
| `GET /gallery/photos/{file_id}` | `gallery:view` | 一张照片的事件、地点、标签，有 `gallery:people` 时还有每张脸是谁 |
| `POST /gallery/photos/place` | `gallery:view`、`gallery:edit` | 给照片指定地点，或清掉 |
| `GET /gallery/people` | `gallery:view`、`gallery:people` | 人物，有名字的在前 |
| `GET /gallery/people/{person_id}` | `gallery:view`、`gallery:people` | 一个人和他的脸，`review` 为真时先列最可能分错的 |
| `GET /gallery/people/{person_id}/similar` | `gallery:view`、`gallery:people` | 最像的其他人物，用来建议合并 |
| `GET /gallery/people/{person_id}/related` | `gallery:view`、`gallery:people` | 参加过的事件、去过的地点、常一起出现的人 |
| `PATCH /gallery/people/{person_id}` | `gallery:people`、`gallery:edit` | 改名字、备注、封面，隐藏，对应到账号 |
| `DELETE /gallery/people/{person_id}` | `gallery:view`、`gallery:people`、`gallery:edit` | 删掉人物、他的人脸特征和小图，照片不动，找不回来。里面有自己看不到的照片不让删。要先过 `step_up`，站点没有这个能力就没有这个接口 |
| `POST /gallery/people/{person_id}/merge` | `gallery:people`、`gallery:edit` | 并到另一个人 |
| `POST /gallery/faces/{face_id}` | `gallery:people`、`gallery:edit` | 把一张脸移给别人，或另开一个人 |
| `GET /gallery/faces/{face_id}/thumb` | 公开，凭地址里短期有效的签名 | 人脸小图 |
| `GET /gallery/events` | `gallery:view` | 事件列表，能按关键词、地点、年份筛 |
| `GET /gallery/events/{event_id}` | `gallery:view` | 一次事件，有 `gallery:people` 时带上有谁 |
| `GET /gallery/events/{event_id}/related` | `gallery:view` | 相关的材料，由站点给 |
| `POST /gallery/events` | `gallery:view`、`gallery:edit` | 手动建事件，可以顺便放进照片 |
| `PATCH /gallery/events/{event_id}` | `gallery:view`、`gallery:edit` | 改标题、说明、地点、项目和关联文件 |
| `POST /gallery/events/{event_id}/photos` | `gallery:view`、`gallery:edit` | 放进、移出照片 |
| `POST /gallery/events/{event_id}/merge` | `gallery:view`、`gallery:edit` | 并到另一个事件 |
| `DELETE /gallery/events/{event_id}` | `gallery:view`、`gallery:edit` | 解散事件，照片还在，也不会再自动归回来 |
| `GET /gallery/places` | `gallery:view` | 地点列表 |
| `GET /gallery/places/{place_id}` | `gallery:view` | 在这里办过的事件，有 `gallery:people` 时带上出现过的人 |
| `POST /gallery/places` | `gallery:view`、`gallery:edit` | 手动建地点 |
| `PATCH /gallery/places/{place_id}` | `gallery:view`、`gallery:edit` | 改名字、备注、范围、坐标 |
| `POST /gallery/places/{place_id}/merge` | `gallery:view`、`gallery:edit` | 并到另一个地点 |

## 人脸数据

- 人脸特征和小图只存在站点自己的数据库和目录里，插件不发给任何外部服务，本机识别时照片也不出这台电脑。只有第一次用时会去下载模型。
- 照片用网盘的，站点的 `Host` 有 `people` 能力就行，不用写代码。自己写 `Library` 的，把 `accounts` 设成 `True`，再写 `opted_out` 和 `set_opted_out`，`Host` 也要有 `people`。这样人物能对应到账号，本人在 `/gallery/me` 能看到、解除，或者选择不参与，选了就删掉已经对应到他的人脸特征，管到哪见下。
  接口多三个，登录就能用：`GET /gallery/me` 对应到我的人物，`POST /gallery/me/unbind/{person_id}` 解除一个，`POST /gallery/me/opt-out` 选择不参与或改回参与。
  **「不参与」管到哪**，页面上要照实告诉本人，接口回的 `note` 就是给他看的话：
  - 删的是**已经对应到他账号**的人物，连同人脸特征和小图。被分在另一组的、标成「不是这个人」的、管理员先解除了对应的，都不在内，要请管理照片的人处理。
  - 以后的照片仍会算出人脸特征，分到一个没名字的组，不能再对应到他的账号，但有 `gallery:edit` 和 `gallery:people` 的人仍能手写名字。
  - 以前的数据库备份里还有，要等备份过期。
  - 一张脸都不想认的，关掉设置「人脸识别」。

  站点决定人人都参与的，在自己的 `Library` 里写 `may_opt_out = False`，就没有「不参与」的接口，`GET /gallery/me` 里的 `may_opt_out` 是假，页面照它收起按钮。以前选过不参与的照样算数。这样做要事先告诉每个人会认脸。
- 管理照片的人能在接口里删掉一个人物，见「接口」。以后的新照片里他仍会被认成一个没名字的组。
- `photos.album.drop_account(db, 账号编号)` 删掉一个账号的人脸数据，账号停用时用。
- 人脸小图的接口不用登录，因为 `<img>` 带不了登录信息，靠地址里一两个小时有效的签名。签名的钥匙默认每次启动换一把，重启后已经打开的页面要刷新；站点有 `vault` 能力时不会这样，没有的可以传 `signer=Signer(固定的钥匙)`。

## 定时任务和事件

- 定时任务「照片归进事件」每 2 分钟跑一次，站点要定时调 `kit.run_tasks`，不调照片就不会自动归成事件。
- 听 `file.derived`、`file.replaced`、`file.purged` 三个事件，由网盘这类管文件的插件发出，对应上面「照片有变化时告诉插件」的三个函数。

## 前端

安装包是 `eavekit-photos-web`，只有逻辑，要 Vue 3.5，不带页面和样式。`host.api` 要有 `get`、`post`、`patch`、`del`，出错时抛错。

| 函数 | 给出什么 |
|---|---|
| `usePhotoPages(host, () => 条件)` | 一页页的照片，能按人、事件、地点、关键词筛 |
| `usePerson(host, () => 编号)` | 人物、相关的人和事、疑似同一个人的组，改名、合并、移出分错的脸 |
| `useEvent(host, () => 编号)` | 事件、相关材料，改标题、移出照片、合并、解散 |
| `usePlace(host, () => 编号)` | 地点，改名 |

也可以不用它，直接调 `/gallery` 下的接口。

## 数据表

| 表 | 存什么 | 有没有个人信息 |
|---|---|---|
| `gallery_people` | 人物，一组被认为是同一个人的脸，可以有名字、对应到账号。沿用拆出来之前的老表 | 有，人名和账号 |
| `gallery_faces` | 每张脸的位置、特征和属于谁。沿用拆出来之前的老表 | 有，人脸特征，属于敏感信息 |
| `gallery_places` | 地点，名字、坐标、范围。沿用拆出来之前的老表 | 有，精确坐标 |
| `gallery_events` | 事件，标题、起止时间、地点。沿用拆出来之前的老表 | 有，谁整理的 |
| `gallery_opt_outs` | 选择了不参与人脸识别的账号，只在照片用网盘时有内容。沿用同样的开头 | 有，账号编号 |
| `gallery_photos` | 每张照片归到哪个事件和地点，识别做到哪一步。沿用拆出来之前的老表 | 有，照片里认出的内容 |

由框架建。名字不以插件名开头，是因为拆出来之前就有这些表。照片、账号和项目只存编号，站点删照片时要调 `forget`，不然会留下没有照片的脸。

人脸小图在 `faces_dir` 或 `data_dir` 给的目录里，识别时存下，重新识别能再得到。人物的名字、合并和手动整理的结果只在数据库里，要备份。

## 停用和移除

- **从清单里去掉**：图集、人物的接口没有了，照片本身不受影响。六张表和人脸小图都留着。停用期间新加的照片没有登记，再装回来要对它们逐张调 `added`；停用期间彻底删掉的照片要调 `forget`，不然会留下没有照片的脸。
- **人脸数据不会跟着停用消失**。不打算再用，就要按下一条删掉。
- **彻底删除**：删六张 `gallery_` 开头的表，先删 `gallery_photos` 和 `gallery_faces`，再删 `gallery_events`、`gallery_people`、`gallery_places`，然后删人脸小图的目录。人名和整理结果不能恢复，重新识别只能得到没名字的分组。

## 没验证的

- 人脸模型只许非商业用途，商用要换模型，没试过别的。
- 换人脸模型后全部重新识别的过程没走过。
- 照片到几万张以上时，归人的速度没测过。

## 升级记录

### 0.3.1

MySQL、MariaDB 也能用了，以前按时间排的列表会出错，关联账号和不参与也不排队。别的没有变。

要框架 0.1.25。没有升级步骤，能直接退回 0.3.0。

### 0.3.0

要框架 0.1.23。前端照新写法登记。站点自己传菜单的，`photosPlugin({ menus })` 改成 `photosPlugin({ blocks })`，每一项加 `id` 和 `fits: ['page']`，`path` 不变，挪过的位置还在。没有升级步骤，能直接退回 0.2.4，退回时把站点那一处也改回去。

### 0.2.4

加删除人物的接口，前端 `usePerson` 多一个 `remove`。站点要有 `step_up` 能力才有。没有升级步骤，能直接退回 0.2.3。

### 0.2.3

站点能关掉「不参与」的入口，默认开着，见「人脸数据」。没有升级步骤，能直接退回 0.2.2。

### 0.2.2

合并有账号的人物，和本人同时选「不参与」，不会再漏。没有升级步骤，能直接退回 0.2.1。

### 0.2.1

- 「不参与」只删已经对应到本人账号的，说明写清楚了，接口多回一句 `note` 给本人看。
- 起同名时只让出名字，不再接走原来那个人的备注和账号。
- 管理员关联账号和本人选不参与同时发生，不会再漏。

没有升级步骤，能直接退回 0.2.0。

### 0.2.0

- 照片用网盘的，本人也能在 `/gallery/me` 看到对应到自己的人物、解除，或者选择不参与人脸识别。站点的 `Host` 要有 `people` 能力。
- 有名字的人照片都删光以后，名字不再占着，别的人物能改成同名，备注和账号接过去。

多一张表 `gallery_opt_outs`，启动时自己建。能退回 0.1.2，退回后选过不参与的不起作用，所以有人选过就不要退。

### 0.1.2

受限的照片进了回收站、彻底删掉，或者移出事件以后，事件里也不再留着它带来的时间、地点和场景。没有升级步骤，能直接退回 0.1.1。

### 0.1.1

照审查改：

- 看不到的照片，不再从事件、地点、人物和搜索里露出日期、地点、场景和人名。编辑也动不了它们。
- 拍摄位置和地点的坐标，只给有 `files:download` 的人。自己写了 `Library` 的站点用 `shows_gps` 定。
- SQLite 新建的库，人脸编号不再重用，旧的头像地址打不开别的脸。以前建的库不变，要重建表才有。
- 地点的纬度和经度要一起写。以前只写了一个的，不再让网盘的文件处理卡住。
- 照片换成另一张，事件里靠它来的地点和标题一起更新。`save` 能带上识别时的 `sha256`，换过内容的旧结果不收。
- 自动拼的事件标题不再进网盘和图集的搜索，免得带出别的照片的场景；人写的标题和说明照旧。

没有升级步骤，能直接退回 0.1.0。直接调用 `views.event`、`views.place`、`views.person` 的站点，参数变了，看 `eavekit_photos/views.py`。

### 0.1.0

从实验室网站后台拆出来，单独成一个仓库。没有数据库升级步骤。

- 装了网盘的，不写代码就能用。
- 原来那份在用的站点：`eavekit.plugins.photos` 改成 `eavekit_photos`，自己写的 `Library`、五张表和接口都没变。`Recognizer.models()` 换成 `look.share(Models())`。

## 动手改

```bash
pip install vendor/*.whl
pip install --find-links vendor -e '.[dev]'
pytest && (cd web && node --test)
```

许可证：[Apache-2.0](LICENSE)。
