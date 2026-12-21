# story.json schema

`lib/wrapped.py --story story.json` reads this file. Every key is optional. A missing section removes its card. The page is complete without a story file.

The generator stops with a list of errors when the file breaks a rule. It does not write the page then.

## General rules

- The file is one JSON object. An unknown key at any level is an error.
- Each text is a string. A semicolon in a text is an error. A link (`http://` or `https://`) in a text is an error.
- A required text that is empty or holds only spaces is an error.
- A text longer than its limit is an error. The limits are the space that the layout holds at 1280x800 and at 390x844.
- Dates use the form `YYYY-MM-DD`.
- The numbers on the cards come from `data.json`. The story gives words only. Numbers in story texts must come from `digest.md`.

## Glob patterns of work streams

- The generator compares each pattern with the full project path, for example `group/sub/repo`. It uses Python `fnmatch`.
- `*` matches any text, also `/`. So `*/repo_name` matches `a/b/repo_name`, and `group/*` matches all projects below `group` at each depth.
- `?` matches one character. `[abc]` matches one of the characters in the brackets.
- The generator checks the streams in the order of the list. The first stream with a matching pattern takes the project. A later stream does not get it.
- A project without a match goes to "Other". "Other" takes no rank. The top projects card shows it at the end of the "Also" line. The generator prints a warning when "Other" has more active days than the stream at rank 5.

## Keys

| Key | Type | Limits | Card |
|---|---|---|---|
| `person` | string | 60 characters | Not shown. A label for the file. |
| `title` | string | 14 characters, each word 10 characters | Cover and poster, first line. Default: `Your <year>`. |
| `title_accent` | string | 14 characters, each word 10 characters | Cover and poster, second line. Default: `in code`. |
| `chapters` | list | 4 items, not more than the periods with months in `data.json` | One chapter card for each item. Write one chapter for each period of the digest that has months. Write no chapters when the range is shorter than 2 months. Chapter 1 uses the first period with months, and so on. |
| `chapters[].title` | string, required | 28 characters, each word 14 characters | Chapter heading. |
| `chapters[].bullets` | list of strings, required | 3 items, 110 characters each | Notes under the numbers. |
| `chapters[].mrs` | list of strings, required | 6 items | MR or PR titles. Each title must exist in `data.mrs.items` exactly. |
| `streams` | list | 12 items | "Your top projects" card, the quiz card, the "Your year, project by project" card and the poster. With active days in `data.json`, the cards rank the streams by active days. |
| `streams[].name` | string, required | 32 characters | Name of the work stream. |
| `streams[].patterns` | list of strings, required | 1 to 40 items, 120 characters each | Glob patterns on the project path, for example `group/sub/*` or `*/repo_name`. The first stream with a match takes the project. A project without a match goes to "Other". |
| `streams_note` | string | 110 characters | A small note under the ranking. Use it only for a fact that the person confirmed, for example which product a shared library mainly served. Do not explain the count here. The card does that. |
| `platforms` | list | 8 items | "Platforms of the year" card. The number of items also shows as "platforms" on the "By the numbers" card and on the poster. |
| `platforms[].name` | string, required | 16 characters | Platform name. |
| `platforms[].note` | string, required | 26 characters | One short detail. |
| `platforms[].first` | date, required | | First date with evidence in the data. |
| `platforms[].icon` | string, required | one of `arm`, `small_arm`, `industrial_arm`, `dual_arm`, `humanoid`, `mobile`, `sim`, `camera` | Icon. |
| `first_times` | list | 9 items | "First times" timeline. |
| `first_times[].when` | string, required | 6 characters | Short label, for example `Feb`. |
| `first_times[].text` | string, required | 60 characters | What was new. |
| `first_times[].evidence` | string | 60 characters | Where the data shows it. |
| `milestones` | list | 9 items | "Milestones" timeline. |
| `milestones[].date` | date or `""`, required | | `""` shows "date not recorded". |
| `milestones[].text` | string, required | 70 characters | The milestone. |
| `struggles` | list | 3 items | "Where it hurt" card, one block for each item. |
| `struggles[].title` | string, required | 32 characters | Block heading. |
| `struggles[].text` | string, required | 240 characters | Block text in normal weight. Each run of digits shows in bold, also inside a word such as `Q2`. The generator reads no markup. |
| `faster` | list | 4 items | "What made you faster" card. |
| `faster[].lead` | string, required | 40 characters | Bold lead sentence. |
| `faster[].text` | string | 160 characters | Text after the lead. |
| `next_year` | list | 3 items | "For <next year>" card. |
| `next_year[].lead` | string, required | 60 characters | Bold lead sentence. |
| `next_year[].text` | string | 140 characters | Text after the lead. |
| `developer_type` | object | | Developer type card and the poster footer. |
| `developer_type.name` | string, required | 24 characters, each word 12 characters | For example `The Integrator`. The last word shows in the accent color. |
| `developer_type.line` | string, required | 120 characters | One line that explains the type. |
| `developer_type.chips` | list of strings, required | 3 items, 70 characters each | Facts with numbers. Numbers show in bold. |
| `developer_type.badge` | list of strings, required | 1 to 5 items, 18 characters each | Words on the turning badge. |

## Example

The values are invented.

```json
{
  "title": "Your 2031",
  "title_accent": "in code",
  "chapters": [
    {"title": "Getting started",
     "bullets": ["The first MR stayed open 12 days and got 20 review notes.", "Setup of the build pipeline."],
     "mrs": ["Add the first launch file", "Fix the build on the new runner"]},
    {"title": "The long middle",
     "bullets": ["May had 14 commits. That is the lowest month."],
     "mrs": []}
  ],
  "streams": [
    {"name": "Project Alpha", "patterns": ["alpha/*", "*/alpha_*"]},
    {"name": "Shared tools", "patterns": ["tools/*"]}
  ],
  "streams_note": "Shared tools mainly served Project Alpha.",
  "platforms": [
    {"name": "Robot A", "note": "six-axis arm", "first": "2031-02-03", "icon": "arm"},
    {"name": "Simulator B", "note": "test scenes", "first": "2031-04-10", "icon": "sim"}
  ],
  "first_times": [
    {"when": "Feb", "text": "A controller from zero", "evidence": "controller in commits 02-14"}
  ],
  "milestones": [
    {"date": "2031-03-01", "text": "First release of Project Alpha"},
    {"date": "", "text": "Talk at a team meeting"}
  ],
  "struggles": [
    {"title": "Landing work", "text": "5 MRs stayed open for more than 95 days. 3 of 40 closed without merge."},
    {"title": "Environment", "text": "Drivers and containers took more time than the algorithms."},
    {"title": "The same question twice", "text": "The same setup question came in March and again in June."}
  ],
  "faster": [
    {"lead": "Small MRs.", "text": "The median time to merge went down."}
  ],
  "next_year": [
    {"lead": "Close the 5 old MRs."},
    {"lead": "Commit earlier.", "text": "June had 300 prompts and 9 commits."}
  ],
  "developer_type": {
    "name": "The Integrator",
    "line": "You take a robot from the description to the real hardware.",
    "chips": ["2 platforms", "14 repos"],
    "badge": ["URDF", "controllers", "real hardware"]
  }
}
```
