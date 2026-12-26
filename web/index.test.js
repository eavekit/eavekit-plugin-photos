import assert from 'node:assert/strict'
import { test } from 'node:test'
import './testing.js'

const { useEvent, usePerson, usePhotoPages, photosPlugin } = await import('./index.js')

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

test('真的框架收得下，页面的地址没变', async () => {
  const { createKit } = await import('eavekit-web')
  const page = { id: 'page', path: '/here', title: '这一页', component: {}, fits: ['page'] }
  const [block] = createKit({ host: {}, plugins: [photosPlugin({ blocks: [page] })], strict: true }).blocks
  assert.deepEqual([block.key, block.at], ['photos:/here', ['page']])
  assert.deepEqual(createKit({ host: {}, plugins: [photosPlugin()], strict: true }).blocks, [])
})
