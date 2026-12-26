// 照片识别插件的前端逻辑：照片分页，人物、事件、地点的详情和整理。页面和样式由站点自己写。
//
// host.api 要有 get(path, params)、post(path, body)、patch(path, body)、del(path)，都返回数据，出错时抛错。
// 改动的函数出错照样抛给页面，由页面提示；分页列表自己取数，出错交给 onError。
// 人脸小图的地址在 cover 和 thumb 里，是相对接口根地址的，自带短期签名，拼上接口地址就能放进 <img>。
import { ref } from 'vue'
import { definePlugin } from 'eavekit-web'

export const photosPlugin = ({ blocks = [] } = {}) => definePlugin({ name: 'photos', protocol: '0.1', blocks })

const BASE = '/gallery'

// 只认最后一次：换了一个人之后，上一个人晚到的响应要丢掉
function latest() {
  let n = 0
  const check = (my) => () => my === n
  const turn = () => check(++n)
  turn.now = () => check(n)
  return turn
}

// 一页页取的照片。params 是返回筛选条件的函数，例如 () => ({ event_id: 3 })，条件有
// event_id、place_id、person_id、q、no_event、folder、recursive
export function usePhotoPages(host, params = () => ({}), { size = 200, onError = () => {} } = {}) {
  const photos = ref([])
  const total = ref(0)
  const loading = ref(false)
  const turn = latest()
  let pages = 1

  // 改了照片归属后页数会错位，所以刷新时已经展开的几页一起重取
  async function fetchPages(from, to) {
    const fresh = turn()
    const p = params()
    loading.value = true
    try {
      const rs = await Promise.all(Array.from({ length: to - from + 1 }, (_, i) => host.api.get(`${BASE}/photos`, { ...p, page: from + i, page_size: size })))
      if (!fresh()) return
      const old = from > 1 ? photos.value : []
      const have = new Set(old.map((x) => x.id))
      photos.value = [...old, ...rs.flatMap((r) => r.items).filter((x) => !have.has(x.id) && have.add(x.id))]
      total.value = rs.at(-1).total
      pages = to
    } catch (e) { if (fresh()) onError(e) } finally { if (fresh()) loading.value = false }
  }
  // reset：换了条件，回到第一页
  function reload(reset = false) {
    if (reset) { pages = 1; photos.value = []; total.value = 0 }
    return fetchPages(1, pages)
  }
  const more = () => fetchPages(pages + 1, pages + 1)
  return { photos, total, loading, reload, more }
}

// 一个人物。id 是返回编号的函数，编号变了就调 load(true)
export function usePerson(host, id, { onError } = {}) {
  const url = () => `${BASE}/people/${id()}`
  const person = ref(null)
  const related = ref(null) // 参加的事件、去过的地点、常一起出现的人、提到他的材料
  const similar = ref([]) // 可能是同一个人的其他组
  const others = ref([]) // 其他有名字的人，给「合并到」用
  const review = ref(false) // 脸按相似度从低到高排，先看最可能分错的
  const pages = usePhotoPages(host, () => ({ person_id: id() }), { onError })
  const turn = latest()

  async function loadPerson() {
    const fresh = turn.now()
    const r = await host.api.get(url(), { review: review.value || '' })
    if (fresh()) person.value = r
  }
  async function load(reset = false) {
    const fresh = turn()
    if (reset) person.value = related.value = null
    try {
      await loadPerson()
      if (!fresh()) return
      host.api.get(`${url()}/related`).then((r) => { if (fresh()) related.value = r }).catch(() => {})
      pages.reload(reset)
      const [sim, named] = await Promise.all([host.api.get(`${url()}/similar`), host.api.get(`${BASE}/people`, { named: true, page_size: 200 })])
      if (!fresh()) return
      similar.value = sim.items
      others.value = named.items.filter((x) => x.id !== id())
    } catch (e) { if (fresh()) throw e } // 已经换了人，上一个人的错误不用管
  }
  // body 里可以有 name、note、hidden、user_id、cover_face_id
  async function save(body) {
    await host.api.patch(url(), body)
    await loadPerson()
  }
  const mergeInto = (into) => host.api.post(`${url()}/merge`, { into })
  async function absorb(other) {
    await host.api.post(`${BASE}/people/${other}/merge`, { into: id() })
    await load()
  }
  // 这张脸不是他，以后也不会自动归回来
  async function reject(faceId) {
    await host.api.post(`${BASE}/faces/${faceId}`, { person_id: null })
    person.value.faces = person.value.faces.filter((x) => x.id !== faceId)
    await load()
  }
  // 删掉人物和人脸特征，照片不动，找不回来。给 { faces, photos }。站点做不到重新验证身份时没有这个接口
  const remove = () => host.api.del(url())
  return { person, related, similar, others, review, pages, load, loadPerson, save, mergeInto, absorb, reject, remove }
}

// 一次事件
export function useEvent(host, id, { onError } = {}) {
  const url = () => `${BASE}/events/${id()}`
  const event = ref(null)
  const documents = ref([]) // 站点给的相关材料
  const pages = usePhotoPages(host, () => ({ event_id: id() }), { onError })
  const turn = latest()

  async function load(reset = false) {
    const fresh = turn()
    if (reset) event.value = null
    try {
      const r = await host.api.get(url())
      if (!fresh()) return
      event.value = r
      pages.reload(reset)
      host.api.get(`${url()}/related`).then((x) => { if (fresh()) documents.value = x.documents }).catch(() => { if (fresh()) documents.value = [] })
    } catch (e) { if (fresh()) throw e }
  }
  // body 里可以有 title、description、place_id、project_id。title 传空就改回自动起名
  async function save(body) {
    await host.api.patch(url(), body)
    await load()
  }
  // 移出照片。自动建的事件空了会消失，这时返回 false
  async function removePhotos(ids) {
    const r = await host.api.post(`${url()}/photos`, { remove: ids })
    if (r.deleted) return false
    await load()
    return true
  }
  const mergeInto = (into) => host.api.post(`${url()}/merge`, { into })
  const dissolve = () => host.api.del(url())
  return { event, documents, pages, load, save, removePhotos, mergeInto, dissolve }
}

// 一个地点
export function usePlace(host, id, { onError } = {}) {
  const url = () => `${BASE}/places/${id()}`
  const place = ref(null)
  const pages = usePhotoPages(host, () => ({ place_id: id() }), { onError })
  const turn = latest()

  async function load(reset = false) {
    const fresh = turn()
    if (reset) { place.value = null; pages.reload(true) }
    try {
      const r = await host.api.get(url())
      if (fresh()) place.value = r
    } catch (e) { if (fresh()) throw e }
  }
  async function save(body) {
    await host.api.patch(url(), body)
    await load()
  }
  return { place, pages, load, save }
}
