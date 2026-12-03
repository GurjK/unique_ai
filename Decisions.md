# Key Coding Decisions

## Pipeline for Retrieval for SEC Form D

For simplicity of this project, for building this pipeline to retrieve SEC form D data I looked at several options including the following

- Downloading the quarterly zip files that SEC provides for FORM D
- Using the EdgarTools to easily retrieve the SEC Data
- Using the Direct SEC index + XML parser

Option 1 seemed the simplest however, the data is only available until 9/30/2026, which means we would not meet the task of retrieving the last 18 months of data. Therefore, it came between relying on the EdgarTools library to retrieve SEC data and 

## Filtering Decisions for the Data
- Filtered for only the last 18 months: June 2025 - November 2026
- Only included files that were edgarSubmission
- For Part A -- decided to pick 1500 records from across the 18 month period. This was a simple approach and we use about ~1.6% of all available records.

## Areas where there may be mistakes
- Incorrectly parsed the SEC Fields for only one value when multiple could exist. There was a time constraint so wanted to make sure everything was done in time. 
- Missed records when determing if a real person was filing the form and not under an entity. Entity logic is incomplete
- Missing records where determining if a the signature was done under a company and not a person.
- Due to lack of time other sources that were also being used was done very quickly. A through search was not done on this. Other sources that I would have investiagted would include Cobalt Intelligence, an API for broadly searching company websites, other state websites, California business search, Glief API,OpenRegistry, and Open Corporates.


## Where AI was used
- To determine structure of the SEC FORM when downloading the raw data
- regex help for parsing out XML part of files
- For data validation functions
- For formatting print statemetns prettier
- To evaluate the possible options for two other sources to incorporate into the download pipeline
- For part 3, asked AI to find links that were not SEC based to help confirm the manual labelling of these!
- For part 4, 

