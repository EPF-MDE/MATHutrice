from sqlmodel import create_engine, Session
from mathutrice import settings

engine = create_engine(settings.DATABASE_URL, hide_parameters=True)

async def get_session():
    with Session(engine) as session:
        yield session