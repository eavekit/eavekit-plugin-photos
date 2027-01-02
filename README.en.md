<img src="docs/banner.svg" width="100%" alt="Photo Recognition: let photos say their own names">

# Photo Recognition

[简体中文](README.md) | English

[![Version](https://img.shields.io/github/v/release/eavekit/eavekit-plugin-photos?label=Version)](https://github.com/eavekit/eavekit-plugin-photos/releases/latest)
[![Tests](https://img.shields.io/github/actions/workflow/status/eavekit/eavekit-plugin-photos/check.yml?event=pull_request&label=Tests)](https://github.com/eavekit/eavekit-plugin-photos/actions/workflows/check.yml)
[![Framework](https://img.shields.io/badge/dynamic/regex?url=https%3A%2F%2Fraw.githubusercontent.com%2Feavekit%2Feavekit-plugin-photos%2Fmain%2Fpyproject.toml&search=eavekit%3E%3D%28%5B0-9.%5D%2B%29&replace=%E2%89%A5%20$1&label=Framework&color=blue)](https://github.com/eavekit/eavekit/releases)
[![Python](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Feavekit%2Feavekit-plugin-photos%2Fmain%2Fpyproject.toml&label=Python)](https://www.python.org/downloads/)
[![License](https://img.shields.io/github/license/eavekit/eavekit-plugin-photos?label=License)](LICENSE)

Recognizes text, faces and scenes in photos, and groups them by person, event and place.

> - **The face model buffalo_l is for non-commercial use only.** For commercial use, switch to another model or turn off the “Face recognition” setting.
> - **Face data is sensitive information.** Before you offer this to other people, tell them that faces are recognized and that they can opt out at `/gallery/me`. See [Face data](#face-data). If your site has no `people` capability, they can't opt out themselves, so don't offer it to others.

## What it does

- Recognizes text, faces and scenes in photos, and groups the faces of the same person. Once you name them, you can find photos by person.
- Groups photos into events by when they were taken, and into places by GPS.
- Recognition can run on a computer with a graphics card or on the same machine. The models don't run in the website's process. Without any device for recognition, photos are still grouped into events and places, and you can browse and organize them.
- Available in Simplified Chinese and English.

It doesn't come with a page, store photos (they're in Drive or on your site), or send photos to outside services.

`examples/site.py` and `examples/site.html` are an example you can run as it is. All it needs is a folder of photos. How to run it is described at the top of the files.

## Install and turn on

```bash
pip install vendor/*.whl
pip install 'eavekit-photos[pinyin]'   # download the packages from Releases
```

To pause recognition, turn off the `gallery_faces` and `gallery_scene` settings. What's already recognized is kept. To stop using the plugin altogether, remove it from the list and restart.

### Use photos in Drive

With Drive installed, no arguments are needed. The photos are the images in Drive, with the same permissions:

```python
kit = Kit(Site(), [DrivePlugin(), PhotosPlugin()])
```

A scheduled task registers the photos already in Drive, 200 at a time. Recognized text, places, events and scenes are saved back to Drive, where they can be searched too. Only users with `gallery:people` can search for people's names, in the gallery.

### Use photos stored elsewhere

Your site subclasses `Library` to say where photos are and who may see them:

```python
class Folder(Library):
    model = Pic                                  # your own ORM class, with an integer id and a nullable taken_at

    def visible(self, db, user, stmt):           # keeps only photos this user may see. This alone decides access
        return stmt.where(Pic.owner == user.id)

photos = PhotosPlugin(Folder())
kit = Kit(Site(), [photos])
```

All arguments of `PhotosPlugin` are optional. Without `library`, Drive is used. `faces_dir` changes the folder for small face images, and `signer` sets a fixed signing key for their addresses.

`Library` needs only the two things above. Everything else has a default, described in `eavekit_photos/library.py`:

| Function | By default |
|---|---|
| `alive` | Every photo in the table counts as existing. Sites with a trash need to write this |
| `show`, `cover` | Return only the ID and when it was taken. The page builds the image's address |
| `gps` | Photos aren't grouped into places automatically |
| `shows_gps` | Returns coordinates to everyone who can view the gallery |
| `search` | Searches people, places, events and scenes, including by pinyin |
| `labels_changed` | Does nothing. To search photos in your site's own search, save the labels here |
| `save_text` | Drops the recognized text |
| `queue` | Nothing is queued. Call `todo` yourself to get work |
| `person_more`, `event_more` | No information of your site's own |

Tell the plugin when a photo changes. None of these functions commits the transaction. The caller does:

| When | Call | Matching event |
|---|---|---|
| A photo is ready or has to be recognized again | `photos.album.added(db, photo)` | `file.derived` |
| A photo's content was replaced | `photos.album.replaced(db, photo)` | `file.replaced` |
| Before permanent deletion | `photos.album.forget(db, id)` | `file.purged` |

With a storage plugin that sends these events, you don't need to call them.

Times need a time zone. SQLite doesn't store one, so convert to UTC before writing. Dates are worked out in Beijing time.

### Ways to recognize

| Kind | Model | Size (about) |
|---|---|---|
| `ocr` text | RapidOCR, with Chinese built in | Tens of MB |
| `faces` faces | InsightFace buffalo_l, **non-commercial use only** | 280 MB |
| `scene` scene tags | Chinese-CLIP | 750 MB |

There are three ways. Choose one:

1. **On the same machine.** Run `pip install 'eavekit-photos[local]'` and use `local.Recognizer`:

   ```python
   look = Recognizer("models")
   for pic in photos.todo(db, "faces"):
       of = pic.sha256                       # leave it out if there's no such column
       photos.save(db, "faces", pic, look.run("faces", photo_path), of)   # for photos in Drive: kit.service("files.photos").path(db, pic)
       db.commit()
   ```

   It also works without a graphics card, only slower. The website starts even if these packages aren't installed. `look.missing(kind)` returns what's missing.
2. **On a node with a graphics card.** Add your job queue in `queue`, and nodes pick up the work. `photos.params(kind)` returns the parameters to pass to the node. Give the result to `photos.save`.
3. **Your own way.** Produce results in the format below and give them to `photos.save`.

Format of the results:

| Kind | Content |
|---|---|
| `ocr` | `{"text": text, "engine": name, "seconds": time}` |
| `faces` | `{"faces": [{"embedding", "box", "kps", "score", "size", "thumb"}]}`. `embedding` is the base64 of 512 float32 values. It can't be compared with old data after you change the model, so everything has to be recognized again. `box` is left, top, right, bottom, and `kps` are five key points, all as fractions of the original image. `size` is the face's size in pixels, and `thumb` is the base64 of a small JPEG |
| `scene` | `{"tags": [{"label": tag, "score": probability}]}` |

**With the Search plugin**: semantic image search and scene tags use the same model by default. `LocalEmbedder(look.share(Models()))` lets both share one copy, so it isn't loaded into graphics memory twice. `Models` is in `eavekit_search.models`.

### Face data

- Face data and small face images are kept only in your site's own database and folders. The plugin doesn't send them to any outside service. When recognition runs on the same machine, photos never leave it, and the network is needed only to download the models the first time.
- A person can be linked to an account. They can see this at `/gallery/me`, unlink it, or opt out. When they opt out, the face data already linked to them is deleted.
  - If photos are in Drive, your site's `Host` only has to provide the `people` capability, with no code to write.
  - If you write your own `Library`, set `accounts` to `True` and write `opted_out` and `set_opted_out`. `Host` has to provide `people` too.
- This adds three routes for anyone signed in: `GET /gallery/me` returns the people linked to them, `POST /gallery/me/unbind/{person_id}` removes a link, and `POST /gallery/me/opt-out` opts out or back in.
- **What “opting out” covers.** The page has to tell people this honestly. The `note` in the result is the text to show them:
  - What's deleted are people **already linked to their account**, with the face data and small images. Faces grouped elsewhere, faces marked as “not this person”, and links an administrator already removed aren't included. For those, they have to contact whoever manages the photos.
  - Face data is still calculated for later photos and goes into unnamed groups. These can't be linked to their account any more, but users with `gallery:edit` and `gallery:people` can still name them by hand.
  - Earlier database backups still have the data until they expire.
  - If no faces should be recognized at all, turn off the “Face recognition” setting.
- If your site decides that everyone takes part, set `may_opt_out = False` in your own `Library`. There's then no route for opting out, and `may_opt_out` in the result of `GET /gallery/me` is false, so that the page can hide the button. Earlier opt-outs still apply. If you do this, you must tell everyone beforehand that faces are recognized.
- People who manage photos can delete a person through the API. See [API](#api). In later photos, that person is still recognized as an unnamed group.
- `photos.album.drop_account(db, account_id)` deletes an account's face data. Use it when you disable an account.
- `<img>` can't carry a sign-in, so the route for small face images doesn't need one. It's checked by a signature in the address that's valid for an hour or two. By default the signing key changes at every start, and open pages need refreshing after a restart. Sites with the `vault` capability aren't affected. Without it, you can pass in `signer=Signer(fixed_key)`.

### Scheduled task and events

- The scheduled task “Group photos into events” runs every 2 minutes. Your site has to call `kit.run_tasks` regularly. Otherwise photos aren't grouped into events automatically.
- It listens for the three events `file.derived`, `file.replaced` and `file.purged`, sent by Drive and other plugins that manage files.

### Front end

The package is `eavekit-photos-web`. It has only the logic, needs Vue 3.5, and includes no pages or styles. `host.api` has to provide `get`, `post`, `patch` and `del`, which throw when something goes wrong. You can also skip it and call the routes under `/gallery` directly.

| Function | What it provides |
|---|---|
| `usePhotoPages(host, () => filters)` | Lists photos page by page, filtered by person, event, place and keyword |
| `usePerson(host, () => id)` | A person, related people and events, and groups that may be the same person, with rename, merge and moving out faces that don't belong |
| `useEvent(host, () => id)` | An event and related material, with editing the title, moving photos out, merging and ungrouping |
| `usePlace(host, () => id)` | A place, with rename |

### Not yet tested

- The face model is for non-commercial use only. Commercial use needs another model, and no others have been tested.
- Changing the face model and recognizing everything again hasn't been tested.
- How fast people are grouped with tens of thousands of photos or more hasn't been tested.

## Dependencies

No other plugin is required.

- Requires framework 0.1.32 or later. Without `library`, requires Drive 0.1.2 or later.
- Your site's `Host`: needs the `storage` capability for small face images if `faces_dir` isn't passed in, and `people` to look up users by ID if `Library.accounts` is true.
- Optional: to recognize on the same machine, run `pip install 'eavekit-photos[local]'`. Your site starts without it too. To recognize on nodes, your site needs its own job queue.
- Optional: the `vault` capability, to sign the addresses of small face images.
- The three recognition files in `local/` and `fetch.py` don't import any other module, so a node program can copy them as they are.

## Settings

| Key | Name | Default | Description |
|---|---|---|---|
| `gallery_faces` | Face recognition | On | When this is off, no more faces are recognized |
| `gallery_scene` | Scene tags | On | When this is off, no more scene tags are added |
| `face_threshold` | Same-person similarity threshold | 0.45 | From this value up, two faces count as the same person. A higher value makes smaller groups with fewer wrong merges |
| `face_min_size` | Smallest face | 40 | In pixels. Smaller faces don't create a new person but can join an existing one |
| `event_gap_hours` | Event gap | 4 | In hours. Photos no further apart than this go into the same event |
| `place_radius_m` | Place radius | 500 | In meters. Photos no further apart than this go into the same place |
| `scene_labels` | Scene tag list | Empty | Separate with commas. The built-in tags are used if it's empty |

## Permissions

| Key | What it allows | Suggested for |
|---|---|---|
| `gallery:view` | View the photo wall, events and places | All members |
| `gallery:edit` | Organize photos: rename, merge, move, ungroup | People who organize photos |
| `gallery:people` | View people and faces. Without it, people's names aren't shown and photos can't be found by person | Regular members, not visitors |

- `Library.visible` decides which photos someone may see, not these permissions. Events, places and people follow the same rule: if they contain no photo that someone may see, they're treated as not existing. If some photos can't be seen, the time, place, count and automatic title are worked out only from those that can, and the whole can't be ungrouped or merged.
- A place given to an event by hand is shown only to users who can open that place: it contains a photo they may see, or has no photos yet.
- When you rename a person, another person of the same name who appears only in photos you can't see is treated as not existing. So there may be two people of the same name, whom you can merge.
- Titles and descriptions written by hand are visible to everyone who can see the event. Don't put anything there that shouldn't be public.
- `Library.shows_gps` decides who sees where a photo was taken and a place's coordinates. With Drive, only users with `files:download` do.

## API

| Route | Who can call it | What it does |
|---|---|---|
| `GET /gallery/summary` | `gallery:view` | Returns how many there are of each kind, without people if `gallery:people` is missing |
| `GET /gallery/photos` | `gallery:view` | Lists photos, filtered by person, event, place, keyword and folder. Filtering by person needs `gallery:people` |
| `GET /gallery/photos/{file_id}` | `gallery:view` | Returns a photo's event, place and tags, and with `gallery:people` the person for each face |
| `POST /gallery/photos/place` | `gallery:view`, `gallery:edit` | Sets or clears the place of photos |
| `GET /gallery/people` | `gallery:view`, `gallery:people` | Lists people, those with a name first |
| `GET /gallery/people/{person_id}` | `gallery:view`, `gallery:people` | Returns a person and their faces. If `review` is true, those most likely to be wrong come first |
| `GET /gallery/people/{person_id}/similar` | `gallery:view`, `gallery:people` | Returns the most similar other people, to suggest merging |
| `GET /gallery/people/{person_id}/related` | `gallery:view`, `gallery:people` | Returns the events they took part in, places they went to and people they often appear with |
| `PATCH /gallery/people/{person_id}` | `gallery:people`, `gallery:edit` | Changes the name, note and cover, hides them, or links them to an account |
| `DELETE /gallery/people/{person_id}` | `gallery:view`, `gallery:people`, `gallery:edit` | Deletes a person with their face data and small images. Photos don't change. This can't be undone. Not allowed if it includes photos you may not see. Needs to pass `step_up`, and the route isn't there if the site doesn't have that capability |
| `POST /gallery/people/{person_id}/merge` | `gallery:people`, `gallery:edit` | Merges them into another person |
| `POST /gallery/faces/{face_id}` | `gallery:people`, `gallery:edit` | Moves a face to another person or a new one |
| `GET /gallery/faces/{face_id}/thumb` | Public, with a short-lived signature in the address | Returns the small face image |
| `GET /gallery/events` | `gallery:view` | Lists events, filtered by keyword, place and year |
| `GET /gallery/events/{event_id}` | `gallery:view` | Returns an event, and with `gallery:people` who appears in it |
| `GET /gallery/events/{event_id}/related` | `gallery:view` | Returns related material, provided by your site |
| `POST /gallery/events` | `gallery:view`, `gallery:edit` | Creates an event by hand, with photos if you like |
| `PATCH /gallery/events/{event_id}` | `gallery:view`, `gallery:edit` | Changes the title, description, place, project and linked files |
| `POST /gallery/events/{event_id}/photos` | `gallery:view`, `gallery:edit` | Adds photos or takes them out |
| `POST /gallery/events/{event_id}/merge` | `gallery:view`, `gallery:edit` | Merges it into another event |
| `DELETE /gallery/events/{event_id}` | `gallery:view`, `gallery:edit` | Ungroups an event. The photos are kept and aren't grouped automatically again |
| `GET /gallery/places` | `gallery:view` | Lists places |
| `GET /gallery/places/{place_id}` | `gallery:view` | Returns the events at a place, and with `gallery:people` who has appeared there |
| `POST /gallery/places` | `gallery:view`, `gallery:edit` | Creates a place by hand |
| `PATCH /gallery/places/{place_id}` | `gallery:view`, `gallery:edit` | Changes the name, note, range and coordinates |
| `POST /gallery/places/{place_id}/merge` | `gallery:view`, `gallery:edit` | Merges it into another place |

## Tables

| Table | What it stores | Personal data |
|---|---|---|
| `gallery_people` | People, meaning groups of faces treated as the same person, which can be named and linked to an account. Dates from before this was a separate plugin | Yes, names and accounts |
| `gallery_faces` | Each face's position, face data and person. Dates from before this was a separate plugin | Yes, face data, which is sensitive information |
| `gallery_places` | Each place's name, coordinates and range. Dates from before this was a separate plugin | Yes, exact coordinates |
| `gallery_events` | Each event's title, start and end, and place. Dates from before this was a separate plugin | Yes, who organized it |
| `gallery_opt_outs` | Accounts that opted out of face recognition. Has content only if photos are in Drive. Uses the same prefix | Yes, account IDs |
| `gallery_photos` | Each photo's event and place, and how far recognition has got. Dates from before this was a separate plugin | Yes, what was recognized in the photo |

- The framework creates the tables. Their names don't start with the plugin's name because they existed before it became a separate plugin.
- Only IDs are stored for photos, accounts and projects. Your site has to call `forget` when it deletes a photo. Otherwise faces without a photo are left behind.
- Small face images are in the folder set by `faces_dir` or `data_dir`, and can be made again by recognizing again. People's names, merges and what you organized by hand are only in the database, so back it up.

## Disable and remove

- **Disable**: the gallery and people routes stop working, photos aren't affected, and the six tables and small face images are kept. Photos added while it's disabled aren't registered, so call `added` for each one after you install it again. For photos permanently deleted in the meantime, call `forget`. Otherwise faces without a photo are left behind.
- **Disabling doesn't delete face data.** If you no longer need it, delete it as described next.
- **Remove**: drop the six tables that start with `gallery_`: first `gallery_photos` and `gallery_faces`, then `gallery_events`, `gallery_people`, `gallery_places` and `gallery_opt_outs`. Finally, delete the folder of small face images. Names and what you organized can't be recovered. Recognizing again gives you only unnamed groups.

## Upgrade notes

For what changed in each version, how to upgrade and whether you can roll back, see [CHANGELOG.md](CHANGELOG.md) (Chinese).

## Development

```bash
pip install vendor/*.whl
pip install --find-links vendor -e '.[dev]'
pytest && (cd web && node --test)
```

## License

[Apache-2.0](LICENSE)
