from sqlmodel import create_engine, Session
import os
from dotenv import load_dotenv


load_dotenv()

# A query's error text leaves with the error, to PostHog when it is on: without
# hide_parameters it would hold the query's values, such as a student's message.
engine = create_engine(os.getenv("DATABASE_URL"), hide_parameters=True)

def get_session():
    with Session(engine) as session:
        yield session