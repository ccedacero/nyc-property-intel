---
title: "NY Post's Subway Crime Ranking, Rebuilt: All 428 Stations"
slug: /nyc-subway-crime-ranking-ny-post-rebuilt
breadcrumb: "NY Post Subway Ranking, Rebuilt"
meta_description: "The NY Post ranked Sutphin Blvd NYC's worst subway station for crime. We rebuilt the ranking from NYPD and MTA open data for all 428 stations."
primary_keyword: most dangerous subway stations nyc ny post
secondary_keywords:
  - sutphin blvd subway station crime
  - nyc subway station crime ranking 2026
  - 149 st grand concourse crime
  - broadway junction station crime
  - nyc subway crime by station full list
author: NYC Property Intel
date: 2026-12-12
---

# We Rebuilt the NY Post's Subway Crime Ranking From Open Data: All 428 Stations

On December 9, 2026 the New York Post published "The most dangerous subway stations in NYC — and the borough with 5 of the worst." It ranked Sutphin Blvd on the F line in Jamaica, Queens first, but printed numbers for only four stations. The data it used is public, so we rebuilt the analysis for **every one of the city's 428 station complexes** and put it on an [interactive map with the full list](/nyc-subway-crime-by-station).

> ### Key takeaways
> - **The Post's top results reproduce exactly.** Counting the same six crime types from January through September 2026, Sutphin Blvd has **18** crimes and 149 St–Grand Concourse **37**, the same counts the Post printed.
> - **Sutphin Blvd (F) has the highest rate:** one major crime per **39,724** entries, **9.6 times** the subway-wide rate of one per 380,918.
> - **Broadway Junction ranks second here, not third,** because NYPD files its incidents under two station names. Counting both gives 35 crimes.
> - **The line ranking matches:** the B, D, 2 and 5 in the Bronx, then the A and C in Brooklyn.
> - **The busiest hubs have the most incidents but low rates:** Times Square logged 101 crimes, at just 1.1 times the average rate.

*Data: [NYPD Complaint Data Current Year To Date](https://data.cityofnewyork.us/Public-Safety/NYPD-Complaint-Data-Current-Year-To-Date-/5uac-w243) (NYC Open Data `5uac-w243`) and [MTA Subway Hourly Ridership](https://data.ny.gov/Transportation/MTA-Subway-Hourly-Ridership-Beginning-2025/5wq4-mkjj) (data.ny.gov `5wq4-mkjj`), January 1 – September 30, 2026. The Post's article: ["The most dangerous subway stations in NYC"](https://www.yahoo.com/news/articles/most-dangerous-subway-stations-nyc-003503109.html) (via Yahoo News). Our full results: [CSV download](/assets/subway-crime/stations.csv). Code: [build script on GitHub](https://github.com/ccedacero/nyc-property-intel/blob/main/scripts/subway_crime/build.py).*

---

## What the Post measured

The Post divided "murders, sex crimes, robberies and assaults in the subway" by MTA station entries, January through September 2026, and compared each station with the system average of one crime per **396,000** entries. It named Sutphin Blvd first (one per 40,770 entries, 870% above average), 149 St–Grand Concourse second (674% above), Broadway Junction third (519% above) and 62 St–New Utrecht Av fourth (421% above). It said five of the top 10 were in the Bronx and that the B train's nine Bronx stops had the highest rate of any line.

Both sources are public. NYPD's year-to-date complaint file tags crimes that happen in the subway with a station name, and NYPD releases it quarterly, which is why the analysis stops at September. The MTA publishes entries for every station by the hour.

## Where our numbers match, and where they don't

| Station | Post: crimes | Rebuilt: crimes | Post: 1 per | Rebuilt: 1 per |
|---|---|---|---|---|
| Sutphin Blvd (F) | 18 | 18 | 40,770 | 39,724 |
| 149 St–Grand Concourse (2, 4, 5) | 37 | 37 | 51,220 | 49,440 |
| Broadway Junction (A, C, J, Z, L) | not given | 35 | 64,030 | 43,156 |
| 62 St / New Utrecht Av (D, N) | not given | 12 | not given | 74,087 |
| Subway-wide | — | 2,552 | 396,000 | 380,918 |

The crime counts match where the Post printed them. The rates differ by about 3% because our entry totals run slightly higher than the Post's, most likely because the MTA revised its ridership figures after the Post pulled them. That shifts every station's rate by a similar amount, so the order doesn't change.

**Broadway Junction is the one real difference.** NYPD records its incidents under two station names. Matching both to the station complex gives 35 crimes and puts it second, ahead of 149 St–Grand Concourse. The Post's figure fits counting only one of the two names.

## The top 15 by rate per entry

Stations with at least 10 crimes, January–September 2026. "Times average" compares each station's rate with the subway-wide rate.

| # | Station | Borough | Crimes | 1 crime per | Times average |
|---|---|---|---|---|---|
| 1 | Sutphin Blvd (F) | Queens | 18 | 39,724 | 9.6× |
| 2 | Broadway Junction (A, C, J, Z, L) | Brooklyn | 35 | 43,156 | 8.8× |
| 3 | 149 St–Grand Concourse (2, 4, 5) | Bronx | 37 | 49,440 | 7.7× |
| 4 | 62 St / New Utrecht Av (D, N) | Brooklyn | 12 | 74,087 | 5.1× |
| 5 | Kingsbridge Rd (B, D) | Bronx | 11 | 85,540 | 4.5× |
| 6 | Fordham Rd (B, D) | Bronx | 16 | 86,354 | 4.4× |
| 7 | Jackson Av (2, 5) | Bronx | 10 | 88,005 | 4.3× |
| 8 | Coney Island–Stillwell Av (D, F, N, Q) | Brooklyn | 29 | 89,744 | 4.2× |
| 9 | 174 St (2, 5) | Bronx | 11 | 93,306 | 4.1× |
| 10 | 125 St (4, 5, 6) | Manhattan | 38 | 107,877 | 3.5× |
| 11 | 125 St (2, 3) | Manhattan | 23 | 110,275 | 3.5× |
| 12 | 3 Av–138 St (6) | Bronx | 13 | 111,084 | 3.4× |
| 13 | Tremont Av (B, D) | Bronx | 12 | 111,605 | 3.4× |
| 14 | E 180 St (2, 5) | Bronx | 12 | 116,388 | 3.3× |
| 15 | Hoyt–Schermerhorn Sts (A, C, G) | Brooklyn | 20 | 117,886 | 3.2× |

The Post's five Bronx stations in its top 10 were 149 St–Grand Concourse, 167 St, Kingsbridge Rd, Fordham Rd and Jackson Av. Four of them are in this top 10. 167 St (B, D) comes out lower here, at 2.9 times average with 10 crimes. One complication: NYPD uses the same name for the Kingsbridge Rd stops on the 4 and on the B/D, so two or three of the 11 complaints counted at Kingsbridge Rd (B, D) may belong to the 4.

## The lines

Adding up each line's stations within a borough gives the same order the Post reported:

| # | Line, borough | Stations | Crimes | Times average |
|---|---|---|---|---|
| 1 | B, Bronx | 9 | 107 | 3.1× |
| 2 | D, Bronx | 10 | 109 | 2.9× |
| 3 | 2, Bronx | 20 | 132 | 2.8× |
| 4 | C, Brooklyn | 16 | 190 | 2.6× |
| 5 | 5, Bronx | 25 | 142 | 2.6× |
| 6 | A, Brooklyn | 8 | 138 | 2.6× |

Our B-line total (107) is close to the Post's 112; the difference comes from how a handful of complaints near shared stations are assigned.

## What the list leaves out

A ranking per entry favours quiet stations, so the busiest hubs barely register. They carry the most incidents:

- **Times Sq–42 St:** 101 crimes, 1.1× average
- **Grand Central–42 St:** 79 crimes, 1.1× average
- **14 St–Union Sq:** 76 crimes, 1.6× average
- **Jackson Hts–Roosevelt Av:** 67 crimes, 2.3× average
- **Atlantic Av–Barclays Ctr:** 50 crimes, 2.3× average

Some other limits to keep in mind:

- **These are complaints, not convictions.** Misdemeanor assault makes up about 57% of the total.
- **Crimes on moving trains** are generally recorded at the nearest station, which can raise the count at a station where a train stops after an incident.
- **Small numbers swing.** Eighteen incidents is enough for first place, so the order below the top few is approximate.
- **Murders don't appear at all.** NYPD publishes homicides without a station name or transit location: none of the 186 murders in its 2026 year-to-date file is tagged to the subway. The Post's count has the same gap, so neither ranking reflects subway homicides reported in the news. Suicides and train strikes aren't crimes and aren't in the data either.

## See every station

The [full interactive map and table](/nyc-subway-crime-by-station) lists all 428 stations, filters by offense type and borough, and offers the data as a CSV download. It will be updated each quarter as NYPD releases new data. For how 2026 compares with last year, see [NYC subway crime in 2026 vs. 2025](/nyc-subway-crime-2026-vs-2025).

## FAQ

### Which NYC subway station did the New York Post rank first?

Sutphin Blvd on the F line in Jamaica, Queens. Rebuilt from the same NYPD and MTA data, it has 18 major crimes from January to September 2026, one per 39,724 entries, about 9.6 times the subway-wide rate.

### Does the Post's ranking hold up?

Its top results reproduce: the same crime counts at Sutphin Blvd (18) and 149 St–Grand Concourse (37), the same leading lines, and four of its five Bronx top-10 stations. The main difference is Broadway Junction, which ranks second when both of the names NYPD uses for it are counted.

### Where does the data come from?

NYPD Complaint Data Current Year To Date on NYC Open Data, which tags subway crimes with a station name, and the MTA's hourly ridership data on data.ny.gov. Both are free to download.

### Why does the ranking stop at September?

NYPD releases year-to-date complaint data with locations once a quarter. October–December 2026 is expected in early 2027.

```json
{
  "@context": "https://schema.org",
  "@graph": [
    {
      "@type": "Article",
      "headline": "We Rebuilt the NY Post's Subway Crime Ranking From Open Data: All 428 Stations",
      "description": "The NY Post ranked Sutphin Blvd NYC's worst subway station for crime. We rebuilt the ranking from NYPD and MTA open data for all 428 stations.",
      "image": "https://nycpropertyintel.com/assets/subway-crime/og.png",
      "author": { "@type": "Person", "@id": "https://nycpropertyintel.com/#person", "name": "Cristian Cedacero", "url": "https://github.com/ccedacero" },
      "publisher": { "@type": "Organization", "name": "NYC Property Intel", "logo": { "@type": "ImageObject", "url": "https://nycpropertyintel.com/assets/logo-400.png", "width": 400, "height": 400 } },
      "datePublished": "2026-12-12",
      "dateModified": "2026-12-12",
      "mainEntityOfPage": { "@id": "https://nycpropertyintel.com/nyc-subway-crime-ranking-ny-post-rebuilt#webpage" },
      "isBasedOn": "https://data.cityofnewyork.us/Public-Safety/NYPD-Complaint-Data-Current-Year-To-Date-/5uac-w243"
    },
    {
      "@type": "FAQPage",
      "mainEntity": [
        { "@type": "Question", "name": "Which NYC subway station did the New York Post rank first?", "acceptedAnswer": { "@type": "Answer", "text": "Sutphin Blvd on the F line in Jamaica, Queens. Rebuilt from the same NYPD and MTA data, it has 18 major crimes from January to September 2026, one per 39,724 entries, about 9.6 times the subway-wide rate." } },
        { "@type": "Question", "name": "Does the Post's ranking hold up?", "acceptedAnswer": { "@type": "Answer", "text": "Its top results reproduce: the same crime counts at Sutphin Blvd (18) and 149 St–Grand Concourse (37), the same leading lines, and four of its five Bronx top-10 stations. The main difference is Broadway Junction, which ranks second when both of the names NYPD uses for it are counted." } },
        { "@type": "Question", "name": "Where does the data come from?", "acceptedAnswer": { "@type": "Answer", "text": "NYPD Complaint Data Current Year To Date on NYC Open Data, which tags subway crimes with a station name, and the MTA's hourly ridership data on data.ny.gov. Both are free to download." } },
        { "@type": "Question", "name": "Why does the ranking stop at September?", "acceptedAnswer": { "@type": "Answer", "text": "NYPD releases year-to-date complaint data with locations once a quarter. October–December 2026 is expected in early 2027." } }
      ]
    }
  ]
}
```
