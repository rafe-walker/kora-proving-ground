"""The fake media catalogue for the media-stack target.

Every title is fictional and every file is a generated test pattern
(ffmpeg testsrc2 and sine). The metadata stand-in (fakenet.py meta) answers
Sonarr and Radarr lookups from here, and stack.sh generates the files from it.
"""

SHOWS = [
    {
        "tvdbId": 900001,
        "title": "Test Pattern Show",
        "slug": "test-pattern-show",
        "firstAired": "2020-01-06",
        "episodes": 8,  # known to Sonarr
        "files": 6,  # present on disk; 7 and 8 are "missing" (normal)
        "sonarr": True,
    },
    {
        "tvdbId": 900002,
        "title": "Color Bar Chronicles",
        "slug": "color-bar-chronicles",
        "firstAired": "2021-02-01",
        "episodes": 4,
        "files": 4,
        "sonarr": True,
    },
]

# A large show only Jellyfin knows: copies of one short file, so a library scan
# takes long enough to pull the drive out from under it.
SAGA = {"title": "Long Pattern Saga", "seasons": 6, "episodes": 25}

MOVIES = [
    {"tmdbId": 900101, "title": "Sine Wave Story", "year": 2021, "seconds": 30, "bitrate": "10M"},
    {"tmdbId": 900102, "title": "The Testcard Matter", "year": 2019, "seconds": 20, "bitrate": "400k"},
    # Not in the library: it arrives by torrent.
    {"tmdbId": 900103, "title": "Gradient Night", "year": 2023, "seconds": 30, "bitrate": "10M", "library": False},
]

# Releases the fake indexer lists and the seeder seeds.
RELEASES = [
    {
        "name": "Gradient.Night.2023.1080p.WEB.h264-PGRP",
        "kind": "movie",
        "tmdbId": 900103,
        "seconds": 30,
        "bitrate": "10M",
        "seed_limit_kib": 100,  # slow on purpose: a long, active download
    },
    {
        "name": "Test.Pattern.Show.S01E07.720p.WEB.h264-PGRP",
        "kind": "tv",
        "tvdbId": 900001,
        "season": 1,
        "episode": 7,
        "seconds": 20,
        "bitrate": "1M",
        "seed_limit_kib": 0,
    },
    {
        "name": "Static.Noise.Special.2020.720p.WEB.h264-PGRP",
        "kind": "movie",
        "tmdbId": 900104,
        "seconds": 20,
        "bitrate": "2M",
        "seed_limit_kib": 32,
    },
]

RUNTIME_MIN = 2  # short runtimes keep the arrs from calling 20 s files "samples"


def episode_title(n):
    return f"Pattern {n}"


def show_json(tvdb_id):
    for show in SHOWS:
        if show["tvdbId"] == tvdb_id:
            break
    else:
        return None
    year, month, _ = show["firstAired"].split("-")
    episodes = []
    for n in range(1, show["episodes"] + 1):
        day = 1 + 7 * (n - 1)
        m = int(month) + (day - 1) // 28
        d = (day - 1) % 28 + 1
        date = f"{year}-{m:02d}-{d:02d}"
        episodes.append(
            {
                "tvdbId": tvdb_id * 100 + n,
                "seasonNumber": 1,
                "episodeNumber": n,
                "absoluteEpisodeNumber": n,
                "title": episode_title(n),
                "airDate": date,
                "airDateUtc": f"{date}T01:00:00Z",
                "runtime": RUNTIME_MIN,
                "overview": "A generated test pattern.",
                "rating": {"count": 0, "value": 0},
            }
        )
    return {
        "tvdbId": tvdb_id,
        "title": show["title"],
        "overview": "A fictional series made of generated test patterns.",
        "slug": show["slug"],
        "firstAired": show["firstAired"],
        "lastAired": episodes[-1]["airDate"],
        "status": "ended",
        "runtime": RUNTIME_MIN,
        "timeOfDay": {"hours": 20, "minutes": 0},
        "network": "PG Test Network",
        "originalLanguage": "en",
        "malIds": [],
        "aniListIds": [],
        "actors": [],
        "genres": ["Documentary"],
        "contentRating": "TV-G",
        "rating": {"count": 0, "value": 0},
        "images": [],
        "seasons": [{"seasonNumber": 1, "images": []}],
        "episodes": episodes,
    }


def movie_json(tmdb_id):
    for movie in MOVIES:
        if movie["tmdbId"] == tmdb_id:
            break
    else:
        return None
    year = movie["year"]
    title = movie["title"]
    slug = title.lower().replace(" ", "-")
    rating = {"count": 0, "value": 0, "origin": "tmdb", "type": "user"}
    return {
        "tmdbId": tmdb_id,
        "imdbId": None,
        "overview": "A fictional film made of generated test patterns.",
        "title": title,
        "originalTitle": title,
        "titleSlug": f"{slug}-{tmdb_id}",
        "ratings": [rating],
        "movieRatings": {"tmdb": rating},
        "runtime": RUNTIME_MIN,
        "images": [],
        "genres": ["Documentary"],
        "keywords": [],
        "year": year,
        "premier": f"{year}-03-01T00:00:00Z",
        "inCinema": f"{year}-03-01T00:00:00Z",
        "physicalRelease": f"{year}-06-01T00:00:00Z",
        "digitalRelease": f"{year}-06-01T00:00:00Z",
        "alternativeTitles": [],
        "translations": [],
        "credits": {"cast": [], "crew": []},
        "studio": "PG Test Studio",
        "youtubeTrailerId": None,
        "certifications": [],
        "status": "Released",
        "collection": None,
        "originalLanguage": "en",
        "homepage": None,
        "recommendations": [],
        "popularity": 1.0,
    }


def tv_files():
    """(relative path under the tv drive, seconds, bitrate, tone Hz) for every episode on disk."""
    out = []
    for i, show in enumerate(SHOWS):
        for n in range(1, show["files"] + 1):
            name = f"{show['title']} - S01E{n:02d} - {episode_title(n)}.mkv"
            out.append((f"{show['title']}/Season 01/{name}", 20, "300k", 300 + 40 * i + 10 * n))
    return out


def movie_files():
    out = []
    for i, movie in enumerate(MOVIES):
        if movie.get("library", True) is False:
            continue
        folder = f"{movie['title']} ({movie['year']})"
        out.append((f"{folder}/{folder}.mkv", movie["seconds"], movie["bitrate"], 500 + 50 * i))
    return out
