CREATE TYPE book_status AS ENUM ('draft', 'published');

CREATE TABLE authors (
    id serial PRIMARY KEY,
    name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE books (
    id serial PRIMARY KEY,
    author_id integer NOT NULL REFERENCES authors (id),
    title varchar(200) NOT NULL,
    status book_status NOT NULL DEFAULT 'draft',
    price numeric(8, 2)
);
