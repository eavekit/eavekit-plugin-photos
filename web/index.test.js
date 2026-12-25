import assert from 'node:assert/strict'
import { register } from 'node:module'
import { test } from 'node:test'

// 检查时不装 vue 和 eavekit-web，给最小的替身
const fake = {
  vue: 'export const ref = value => ({ value }), computed = get => ({ get value () { return get() } })',
  'eavekit-web': 'export const definePlugin = x => x'
}
const hook = `const fake = ${JSON.stringify(fake)}
export const resolve = (name, at, next) => fake[name] ? { url: 'data:text/javascript,' + encodeURIComponent(fake[name]), shortCircuit: true } : next(name, at)`
register(`data:text/javascript,${encodeURIComponent(hook)}`)
const { useEvent, usePerson, usePhotoPages } = await import('./index.js')

test('翻页不重复，刷新时展开的几页一起重取', async () => {
  const asked = []
  const it = usePhotoPages({ api: { get: async (path, p) => { asked.push(p.page); return { items: p.page === 1 ? [{ id: 1 }, { id: 2 }] : [{ id: 2 }, { id: 3 }], total: 3 } } } })
  await it.reload()
  await it.more()
  assert.deepEqual(it.photos.value.map((x) => x.id), [1, 2, 3])
  await it.reload()
  assert.deepEqual(asked, [1, 2, 1, 2])
})

test('换了一个人，上一个人晚到的不要', async () => {
  let id = 1, done
  const late = new Promise((ok) => { done = ok })
  const it = usePerson({ api: { get: async (path) => path === '/gallery/people/1' ? late : path === '/gallery/people/2' ? { id: 2 } : { items: [], total: 0 } } }, () => id)
  const old = it.load(true)
  id = 2
  await it.load(true)
  done({ id: 1 })
  await old
  assert.equal(it.person.value.id, 2)
})

test('事件空了会消失', async () => {
  const it = useEvent({ api: { post: async () => ({ deleted: true }) } }, () => 1)
  assert.equal(await it.removePhotos([1]), false)
})
