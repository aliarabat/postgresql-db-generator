"""Entry point."""
import os
import csv
import string
import secrets
import psycopg2
import pandas as pd
from psycopg2 import Error
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT
from dotenv import load_dotenv


load_dotenv(dotenv_path=".env")

GROUPS = int(os.getenv("GROUPS"))
TEAMS = int(os.getenv("TEAMS"))
OUTPUT_FILE = os.getenv("OUTPUT_FILE")
GENERATE_PASSWORDS = os.getenv("GENERATE_PASSWORDS") == "true"
MAX_CONNECTIONS_PER_USER = int(os.getenv("MAX_CONNECTIONS_PER_USER"))


def generate_pwd(length: int) -> str:
    """
    Generate password of length.

    param: length: int: length of password
    return: str: password
    """
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def save_to_file(data: list[dict], filepath: str):
    """
    Save list of dict into csv filepath.

    param: data: list[dict]: list of dict
    param: filepath: str: path to save file
    """
    headers = data[0].keys()
    with open(filepath, mode="w", newline="", encoding="utf-8") as f:
        dict_writer = csv.DictWriter(f, headers)
        dict_writer.writeheader()
        dict_writer.writerows(data)


def create_db_and_user(
    group: int,
    team: int,
    db_cursor: psycopg2.extensions.cursor,
    remove_previous: bool = False,
) -> dict:
    """
    Create database, user and role.

    param: group: int: group number
    param: team: int: team number
    param: db_cursor: psycopg2.cursor: db cursor
    param: remove_previous: bool: remove previous database, user and role
    return: dict: credentials
    """
    print(
        f"Creating database and user for group {group} team {team} {'with' if GENERATE_PASSWORDS else 'without'} password generation..."
    )
    dbname = f"db0{group}eq{team}"
    usrrole = f"role0{group}eq{team}"
    usrname = f"user0{group}eq{team}"
    if GENERATE_PASSWORDS:
        usrpwd = generate_pwd(16)
    else:
        passwords_file = pd.read_csv(OUTPUT_FILE)
        usrpwd = passwords_file[passwords_file["username"] == usrname][
            "password"
        ].values[0]

    if remove_previous:
        # remove any previous execution data
        print("Removing previous role,user and database...")
        db_cursor.execute(f"DROP DATABASE IF EXISTS {dbname}")
        db_cursor.execute(f"DROP USER IF EXISTS {usrname}")
        db_cursor.execute(f"DROP ROLE IF EXISTS {usrrole}")

    # create database and associate user
    print("Creating database, user and role...")
    db_cursor.execute(f"CREATE DATABASE {dbname}")
    db_cursor.execute(f"CREATE ROLE {usrrole}")
    db_cursor.execute(f"REVOKE CONNECT ON DATABASE {dbname} FROM PUBLIC")
    db_cursor.execute(f"GRANT CONNECT ON DATABASE {dbname} TO {usrrole}")
    db_cursor.execute(f"CREATE USER {usrname} WITH PASSWORD '{usrpwd}'")
    db_cursor.execute(f"GRANT {usrrole} TO {usrname}")
    db_cursor.execute(
        f"ALTER ROLE {usrrole} CONNECTION LIMIT {MAX_CONNECTIONS_PER_USER}"
    )  # limit connections per user

    print("Granting privileges for table creation and modification...")
    db_cursor.execute(f"GRANT ALL PRIVILEGES ON DATABASE {dbname} TO {usrrole}")
    db_cursor.connection.commit()

    # connect directly to the new database
    temp_db = psycopg2.connect(
        database=dbname,
        user=os.getenv("POSTGRES_USER"),  # admin (e.g., postgres)
        password=os.getenv("POSTGRES_PASSWORD"),
        host=os.getenv("DATABASE_HOST"),
        port=os.getenv("DATABASE_PORT"),
    )
    temp_db.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    temp_cursor = temp_db.cursor()

    # --- NEW FIX ---
    # Change schema privileges without transferring ownership
    # 1️⃣ Ensure the schema exists (some minimal DBs might not)
    temp_cursor.execute("CREATE SCHEMA IF NOT EXISTS public;")

    # 2️⃣ Grant creation rights so users can create/drop their own tables
    temp_cursor.execute(f"GRANT CREATE, USAGE ON SCHEMA public TO {usrrole};")

    # 3️⃣ Give ownership-like control over new objects
    temp_cursor.execute(
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {os.getenv('POSTGRES_USER')} IN SCHEMA public "
        f"GRANT ALL ON TABLES TO {usrrole};"
    )
    temp_cursor.execute(
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {os.getenv('POSTGRES_USER')} IN SCHEMA public "
        f"GRANT ALL ON SEQUENCES TO {usrrole};"
    )

    temp_cursor.close()
    temp_db.close()

    return {"username": usrname, "password": usrpwd, "database": dbname}


if __name__ == "__main__":
    try:
        ## create db connection
        db = psycopg2.connect(
            database=os.getenv("POSTGRES_DB"),
            user=os.getenv("POSTGRES_USER"),
            password=os.getenv("POSTGRES_PASSWORD"),
            host=os.getenv("DATABASE_HOST"),
            port=os.getenv("DATABASE_PORT"),
        )
        db.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)

        # init db cursor
        cursor = db.cursor()

        # remove connect privileges from existing databases
        # for dbname in ["repmgr", "postgres", "hvacstore"]:
        #     cursor.execute(f"REVOKE CONNECT ON DATABASE {dbname} FROM PUBLIC")

        # create user accounts and associated databases
        print(
            f"Creating databases ,users and roles for {GROUPS} groups and {TEAMS} teams..."
        )
        credentials = []
        for i in range(1, GROUPS + 1):
            for j in range(1, TEAMS + 1):
                credentials.append(
                    create_db_and_user(i, j, cursor, remove_previous=True)
                )

        save_to_file(credentials, OUTPUT_FILE)
        print("Credentials created successfully in PostgreSQL")

    except (Exception, Error) as error:
        print("Error while connecting to PostgreSQL: ", error)
    finally:
        if db:
            cursor.close()
            db.close()
            print("PostgreSQL connection is closed")
