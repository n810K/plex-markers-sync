# plex-markers-to-jellyfin

Copy the intro and credits markers Plex has already detected into Jellyfin, so Jellyfin shows **Skip Intro** and **Skip Credits** buttons without analyzing your media again.

This helps most when your media is on slow or remote storage (a cloud mount, a NAS over Wi-Fi). Jellyfin's intro detection reads part of every file, while this tool only reads Plex's database.

## How it works

1. Reads the `intro` and `credits` markers from Plex's library database, in read-only mode.
2. Matches each marked file to the Jellyfin movie or episode with the same file path.
3. Adds the markers to Jellyfin as `Intro` and `Outro` media segments through the [Intro Skipper](https://github.com/intro-skipper/intro-skipper) plugin.

The tool only adds what is missing. If an item already has an `Intro` or `Outro` segment, that segment is kept. You can run it as often as you like, for example after Plex detects markers for new episodes.

## Requirements

- Python 3.9 or newer. No third-party packages.
- Plex with intro and/or credits detection enabled (Settings → Library → *Generate intro video markers* / *Generate credits video markers*).
- Jellyfin with the Intro Skipper plugin installed. Tested with Jellyfin 12.4 and Intro Skipper 12.0.8.
- A Jellyfin API key (Dashboard → API Keys).
- Read access to Plex's database file, `com.plexapp.plugins.library.db`. It is usually in:
  - Linux: `/var/lib/plexmediaserver/Library/Application Support/Plex Media Server/Plug-in Support/Databases/`
  - Docker: `<config volume>/Library/Application Support/Plex Media Server/Plug-in Support/Databases/`
  - Windows: `%LOCALAPPDATA%\Plex Media Server\Plug-in Support\Databases\`
  - macOS: `~/Library/Application Support/Plex Media Server/Plug-in Support/Databases/`

## Usage

```sh
export JELLYFIN_API_KEY=your-api-key

python3 plex_markers_to_jellyfin.py \
  --plex-db "/path/to/com.plexapp.plugins.library.db" \
  --jellyfin-url http://localhost:8096 \
  --dry-run
```

`--dry-run` lists what would be added without changing anything. Run the same command without it to apply the changes.

Example output:

```
Plex files with markers: 307, updated: 306, already had markers: 0, not found in Jellyfin: 1, failed: 0
```

### Options

| Option | Description |
| --- | --- |
| `--plex-db PATH` | Plex library database. Required. |
| `--jellyfin-url URL` | Jellyfin server address. Default: `http://localhost:8096`. |
| `--api-key-file PATH` | Read the API key from a file instead of `JELLYFIN_API_KEY`. |
| `--path-map PLEX=JELLYFIN` | Rewrite path prefixes when Plex and Jellyfin see the media at different paths. Can be repeated. |
| `--dry-run` | Show what would change without writing anything. |

### When Plex and Jellyfin use different paths

Files are matched by their full path. If Plex sees a file as `/data/tv/Show/S01E01.mkv` and Jellyfin sees it as `/media/tv/Show/S01E01.mkv`, map the prefix:

```sh
python3 plex_markers_to_jellyfin.py --plex-db library.db --path-map /data/tv=/media/tv --path-map /data/movies=/media/movies
```

Files that still cannot be matched are counted as *not found in Jellyfin* and skipped.

## Details

- Plex times are in milliseconds and Jellyfin's are in 100-nanosecond ticks. The tool converts between them.
- If Plex has several markers of one kind for a file, the tool uses the earliest intro and the last credits (the final credits).
- Plex's database is opened read-only, so it is safe to run while Plex is running.
- The exit code is `1` if any item failed to update, otherwise `0`.

## Running the tests

```sh
python3 -m unittest
```

## License

[MIT](LICENSE)
