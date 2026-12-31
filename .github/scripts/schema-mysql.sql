CREATE TABLE authors (
    id int AUTO_INCREMENT PRIMARY KEY,
    name varchar(200) NOT NULL,
    created_at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE books (
    id int AUTO_INCREMENT PRIMARY KEY,
    author_id int NOT NULL,
    title varchar(200) NOT NULL,
    status enum('draft', 'published') NOT NULL DEFAULT 'draft',
    price decimal(8, 2),
    FOREIGN KEY (author_id) REFERENCES authors (id)
);
