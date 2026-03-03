# Instagram Reels Scraper

Scrapes the Instagram Reels feed, collects video metrics (views, likes, shares, comments, reposts), calculates a weighted rating, and exports the results to an Excel file sorted by rating.

## Prerequisites

- Python 3.10+
- Google Chrome installed

## Setup

```bash
# Create a virtual environment (recommended)
python3 -m venv venv
source venv/bin/activate   # macOS/Linux
# venv\Scripts\activate    # Windows

# Install dependencies
pip install -r requirements.txt
```

## Usage

```bash
python scraper.py
```

1. A Chrome window will open and navigate to Instagram.
2. **Log in to your Instagram account** in that browser window.
3. Return to the terminal and **press Enter** to continue.
4. The script will navigate to the Reels tab, scroll 10 times, and collect data from each reel.
5. When finished, it saves the results to `instagram_reels_data.xlsx` in the project directory.

## Rating Formula

Each reel gets a rating calculated as a weighted sum of raw metric values:

```
Rating = (Views × 50 + Likes × 20 + Shares × 20 + Comments × 5 + Reposts × 5) / 100
```

| Metric   | Weight |
|----------|--------|
| Views    | 50     |
| Likes    | 20     |
| Shares   | 20     |
| Comments | 5      |
| Reposts  | 5      |

## Output

The Excel file (`instagram_reels_data.xlsx`) contains the following columns, sorted by Rating (highest first):

| Column         | Description                        |
|----------------|------------------------------------|
| Instagram Link | Direct URL to the reel             |
| Views          | Number of views/plays              |
| Likes          | Number of likes                    |
| Shares         | Number of shares                   |
| Comments       | Number of comments                 |
| Reposts        | Number of reposts                  |
| Rating         | Calculated weighted rating score   |

## Troubleshooting

- **No data collected**: Instagram frequently changes its DOM structure. The CSS/XPath selectors in `scraper.py` (inside `extract_reel_data()`) may need updating. Open Chrome DevTools on Instagram Reels to inspect the current markup.
- **ChromeDriver errors**: The `webdriver-manager` package auto-downloads the correct ChromeDriver version. Make sure Chrome is up to date.
- **Pop-ups blocking the scraper**: The script attempts to dismiss "Turn on Notifications" dialogs. If other pop-ups appear, dismiss them manually during the login phase.
