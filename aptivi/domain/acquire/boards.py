import polars as pl

from .retriver import retrieve_jobspy_postings, retrive_ats_board_postings
from .transformations import (
    transform_ashby_df,
    transform_greenhouse_df,
    transform_jobspy_df,
    transform_lever_df,
)
from .types import SourceConfig

LEVER_SCHEMAS = {
    "id": pl.String,
    "text": pl.String,
    "hostedUrl": pl.String,
    "applyUrl": pl.String,
    "country": pl.String,
    "categories": pl.Struct({
        "location": pl.String,
        "allLocations": pl.List(pl.String),
        "commitment": pl.String,
    }),
    "workplaceType": pl.String,
    "createdAt": pl.Int64,
    "openingPlain": pl.String,
    "descriptionPlain": pl.String,
    "descriptionBodyPlain": pl.String,
    "additionalPlain": pl.String,
    "lists": pl.List(
        pl.Struct({
            "text": pl.String,
            "content": pl.String,
        })
    ),
    "salaryRange": pl.Struct({
        "min": pl.Float64,
        "max": pl.Float64,
        "currency": pl.String,
        "interval": pl.String,
    }),
}

GREENHOUSE_SCHEMAS = {
    "id": pl.String,
    "internal_job_id": pl.Int64,
    "title": pl.String,
    "absolute_url": pl.String,
    "location": pl.Struct({
        "name": pl.String,
    }),
    "content": pl.String,
    "first_published": pl.String,
}

ASHBY_SCHEMAS = {
    "id": pl.String,
    "title": pl.String,
    "jobUrl": pl.String,
    "applyUrl": pl.String,
    "location": pl.String,
    "secondaryLocations": pl.List(
        pl.Struct({
            "location": pl.String,
        })
    ),
    "workplaceType": pl.String,
    "employmentType": pl.String,
    "publishedAt": pl.String,
    "descriptionPlain": pl.String,
    "compensation": pl.Struct({
        "scrapeableCompensationSalarySummary": pl.String,
    }),
}

JOBSPY_SCHEMAS = {
    "id": pl.String,
    "site": pl.String,
    "job_url": pl.String,
    "job_url_direct": pl.String,
    "title": pl.String,
    "company": pl.String,
    "location": pl.String,
    "date_posted": pl.String,
    "job_type": pl.String,
    "is_remote": pl.Boolean,
    "salary_source": pl.String,
    "interval": pl.String,
    "min_amount": pl.Float64,
    "max_amount": pl.Float64,
    "currency": pl.String,
    "description": pl.String,
}


SOURCES = {
    "greenhouse": SourceConfig(
        schemas=GREENHOUSE_SCHEMAS,
        retrieve_fn=retrive_ats_board_postings,
        transform_fn=transform_greenhouse_df,
        base_url="https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
        params={"content": "true"},
        payload_key="jobs",
    ),
    "ashby": SourceConfig(
        schemas=ASHBY_SCHEMAS,
        retrieve_fn=retrive_ats_board_postings,
        transform_fn=transform_ashby_df,
        base_url="https://api.ashbyhq.com/posting-api/job-board/{slug}",
        params={"includeCompensation": "true"},
        payload_key="jobs",
    ),
    "lever": SourceConfig(
        schemas=LEVER_SCHEMAS,
        retrieve_fn=retrive_ats_board_postings,
        transform_fn=transform_lever_df,
        base_url="https://api.lever.co/v0/postings/{slug}",
        params={"mode": "json"},
    ),

    "jobspy": SourceConfig(
        schemas=JOBSPY_SCHEMAS,
        retrieve_fn=retrieve_jobspy_postings,
        transform_fn=transform_jobspy_df,
    ),
}