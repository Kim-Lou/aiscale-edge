#include "outbox.hpp"
#include "jpeg.hpp"

#include <sqlite3.h>

#include <regex>
#include <stdexcept>

namespace aiscale {
namespace {

void check(sqlite3* db, int code)
{
    if (code != SQLITE_OK) throw std::runtime_error(sqlite3_errmsg(db));
}

void execute(sqlite3* db, const char* sql)
{
    check(db, sqlite3_exec(db, sql, nullptr, nullptr, nullptr));
}

class Statement {
public:
    Statement(sqlite3* db, const char* sql) : db_(db)
    {
        check(db_, sqlite3_prepare_v2(db_, sql, -1, &statement_, nullptr));
    }
    ~Statement() { sqlite3_finalize(statement_); }

    void text(int index, const std::string& value)
    {
        check(db_, sqlite3_bind_text(statement_, index, value.data(),
                                    static_cast<int>(value.size()), SQLITE_TRANSIENT));
    }
    void blob(int index, const std::string& value)
    {
        check(db_, sqlite3_bind_blob(statement_, index, value.data(),
                                    static_cast<int>(value.size()), SQLITE_TRANSIENT));
    }
    void integer(int index, std::int64_t value)
    {
        check(db_, sqlite3_bind_int64(statement_, index, value));
    }
    bool step()
    {
        const int code = sqlite3_step(statement_);
        if (code == SQLITE_ROW) return true;
        if (code == SQLITE_DONE) return false;
        check(db_, code);
        return false;
    }
    std::string bytes(int index) const
    {
        const auto* data = static_cast<const char*>(sqlite3_column_blob(statement_, index));
        return data ? std::string(data, sqlite3_column_bytes(statement_, index)) : std::string{};
    }
    std::int64_t integer(int index) const { return sqlite3_column_int64(statement_, index); }

private:
    sqlite3* db_;
    sqlite3_stmt* statement_ = nullptr;
};

bool isUuid(const std::string& value)
{
    static const std::regex pattern("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}");
    return std::regex_match(value, pattern);
}
}

Outbox::Outbox(const char* file)
{
    try {
        check(db_, sqlite3_open_v2(file, &db_, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE, nullptr));
        check(db_, sqlite3_busy_timeout(db_, 5000));
        Statement journal(db_, "PRAGMA journal_mode=WAL");
        if (!journal.step() || journal.bytes(0) != "wal") throw std::runtime_error("SQLite WAL unavailable");
        journal.step();
        execute(db_, "PRAGMA synchronous=FULL");
        execute(db_, R"sql(
            CREATE TABLE IF NOT EXISTS outbox (
                id INTEGER PRIMARY KEY,
                event_id TEXT NOT NULL UNIQUE,
                metadata TEXT NOT NULL,
                jpeg BLOB NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','synced','attention')),
                receipt TEXT,
                failure_status INTEGER
            );
            CREATE TABLE IF NOT EXISTS outbox_offsets (
                id INTEGER PRIMARY KEY REFERENCES outbox(id) ON DELETE CASCADE,
                minutes INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS outbox_uploads (
                id INTEGER PRIMARY KEY REFERENCES outbox(id) ON DELETE CASCADE,
                jpeg BLOB NOT NULL CHECK (length(jpeg) BETWEEN 1 AND 500000),
                photo_sha256 TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS capture_weighed_offset AFTER INSERT ON outbox
            WHEN json_type(NEW.metadata,'$.weighed_offset_minutes') IS NULL AND
                 strftime('%s',json_extract(NEW.metadata,'$.weighed_at')) IS NOT NULL
            BEGIN
                INSERT OR REPLACE INTO outbox_offsets SELECT NEW.id,
                    (CAST(strftime('%s',json_extract(NEW.metadata,'$.weighed_at'),'localtime') AS INTEGER)
                     - CAST(strftime('%s',json_extract(NEW.metadata,'$.weighed_at')) AS INTEGER))/60;
            END;
            CREATE INDEX IF NOT EXISTS outbox_pending ON outbox (id) WHERE state='pending';
        )sql");
    } catch (...) {
        sqlite3_close(db_);
        throw;
    }
}

Outbox::~Outbox() { sqlite3_close(db_); }

void Outbox::enqueue(const std::string& metadata, const std::string& jpeg)
{
    Statement parse(db_, R"sql(
        SELECT CASE WHEN json_valid(?1) THEN lower(json_extract(?1,'$.event_id')) END
    )sql");
    parse.text(1, metadata);
    parse.step();
    const auto eventId = parse.bytes(0);
    if (!isUuid(eventId)) throw std::invalid_argument("metadata event_id must be a UUID");
    parse.step();

    Statement insert(db_, R"sql(
        INSERT INTO outbox (event_id, metadata, jpeg) VALUES (?, ?, ?)
        ON CONFLICT(event_id) DO NOTHING RETURNING id
    )sql");
    insert.text(1, eventId);
    insert.text(2, metadata);
    insert.blob(3, jpeg);
    if (insert.step()) {
        insert.step();
        return;
    }

    Statement existing(db_, "SELECT metadata,jpeg FROM outbox WHERE event_id=?");
    existing.text(1, eventId);
    if (!existing.step() || existing.bytes(0) != metadata || existing.bytes(1) != jpeg) {
        throw std::runtime_error("event ID already stored with different bytes");
    }
}

std::optional<PendingEvent> Outbox::next() const
{
    std::int64_t id;
    std::string source;
    {
        Statement pending(db_, R"sql(
            SELECT o.id, CASE WHEN u.id IS NULL THEN o.jpeg END
            FROM outbox o LEFT JOIN outbox_uploads u ON u.id=o.id
            WHERE o.state='pending' ORDER BY o.id LIMIT 1
        )sql");
        if (!pending.step()) return std::nullopt;
        id = pending.integer(0);
        source = pending.bytes(1);
    }
    if (!source.empty()) {
        const auto jpeg = compressUploadJpeg(source);
        Statement save(db_, R"sql(
            INSERT INTO outbox_uploads(id,jpeg,photo_sha256) VALUES (?,?,?)
            ON CONFLICT(id) DO NOTHING
        )sql");
        save.integer(1, id);
        save.blob(2, jpeg);
        save.text(3, jpegSha256(jpeg));
        save.step();
    }
    Statement query(db_, R"sql(
        SELECT o.event_id, json_set(
            CASE WHEN z.minutes IS NULL THEN o.metadata
                 ELSE json_insert(o.metadata,'$.weighed_offset_minutes',z.minutes) END,
            '$.photo_size_bytes',length(u.jpeg),'$.photo_sha256',u.photo_sha256
        ), u.jpeg
        FROM outbox o JOIN outbox_uploads u ON u.id=o.id
        LEFT JOIN outbox_offsets z ON z.id=o.id
        WHERE o.id=? AND o.state='pending'
    )sql");
    query.integer(1, id);
    if (!query.step()) return std::nullopt;
    return PendingEvent{id, query.bytes(0), query.bytes(1), query.bytes(2)};
}

bool Outbox::acknowledge(const PendingEvent& event, const std::string& receipt)
{
    Statement parse(db_, R"sql(
        SELECT CASE WHEN json_valid(?1) THEN json_extract(?1,'$.status') END,
               CASE WHEN json_valid(?1) THEN json_extract(?1,'$.event_id') END,
               CASE WHEN json_valid(?1) THEN json_extract(?1,'$.record_id') END
    )sql");
    parse.text(1, receipt);
    parse.step();
    if (parse.bytes(0) != "committed" || parse.bytes(1) != event.eventId || !isUuid(parse.bytes(2))) return false;
    parse.step();
    Statement update(db_, "UPDATE outbox SET state='synced',receipt=? WHERE id=? AND state='pending'");
    update.text(1, receipt);
    update.integer(2, event.id);
    update.step();
    return sqlite3_changes(db_) == 1;
}

void Outbox::quarantine(const PendingEvent& event, long status)
{
    Statement update(db_, "UPDATE outbox SET state='attention',failure_status=? WHERE id=? AND state='pending'");
    update.integer(1, status);
    update.integer(2, event.id);
    update.step();
}

std::string Outbox::counts() const
{
    Statement query(db_, R"sql(
        SELECT json_object('pending',count(*) FILTER (WHERE state='pending'),
                           'synced',count(*) FILTER (WHERE state='synced'),
                           'attention',count(*) FILTER (WHERE state='attention')) FROM outbox
    )sql");
    query.step();
    return query.bytes(0);
}
}
