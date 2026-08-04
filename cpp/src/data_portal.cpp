#include "quant/core/data_portal.hpp"

#include <arrow/api.h>
#include <arrow/io/api.h>
#include <nlohmann/json.hpp>
#if defined(_WIN32)
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <bcrypt.h>
#else
#include <openssl/evp.h>
#endif
#include <parquet/arrow/reader.h>
#include <parquet/statistics.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <fstream>
#include <iomanip>
#include <set>
#include <sstream>
#include <stdexcept>
#include <vector>

namespace quant::core {
namespace {

using json = nlohmann::json;

std::string read_text(const std::filesystem::path& path) {
    std::ifstream stream(path, std::ios::binary);
    if (!stream) {
        throw DomainError("DATA_FILE_MISSING", "Required data file is missing.");
    }
    return {std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>()};
}

std::filesystem::path safe_path(
    const std::filesystem::path& root, const std::string& relative
) {
    const std::filesystem::path candidate(relative);
    if (candidate.is_absolute()
        || std::ranges::any_of(candidate, [](const auto& part) { return part == ".."; })) {
        throw DomainError("UNSAFE_DATA_PATH", "Manifest contains an unsafe file path.");
    }
    const auto normalized_root = std::filesystem::weakly_canonical(root);
    const auto resolved = std::filesystem::weakly_canonical(root / candidate);
    const auto relative_to_root = resolved.lexically_relative(normalized_root);
    if (relative_to_root.empty() || relative_to_root.is_absolute()
        || *relative_to_root.begin() == "..") {
        throw DomainError("UNSAFE_DATA_PATH", "Manifest path escapes the configured data root.");
    }
    return resolved;
}

void verify_hash(const std::filesystem::path& path, const std::string& expected) {
    if (sha256_file(path) != expected) {
        throw DomainError("DATA_HASH_MISMATCH", "Data snapshot file hash verification failed.");
    }
}

struct ParquetSelection {
    std::vector<std::string> columns;
    std::optional<std::string> date_column;
    TradingDate start_date{};
    TradingDate end_date{};
};

std::int32_t days_since_epoch(TradingDate value) {
    using namespace std::chrono;
    const year_month_day date{
        year{value / 10'000},
        month{static_cast<unsigned>((value / 100) % 100)},
        day{static_cast<unsigned>(value % 100)}
    };
    if (!date.ok()) {
        throw DomainError("INVALID_DATE", "A Parquet selection date is invalid.");
    }
    return static_cast<std::int32_t>((sys_days{date} - sys_days{}).count());
}

ParquetSelection dataset_selection(
    const std::string& dataset, TradingDate start_date, TradingDate end_date
) {
    if (dataset == "instruments") {
        return {{"instrument_id", "asset_type"}, std::nullopt, start_date, end_date};
    }
    if (dataset == "trade_calendar") {
        return {{"trade_date", "is_open"}, "trade_date", start_date, end_date};
    }
    if (dataset == "adjusted_daily_bars") {
        return {{"instrument_id", "trade_date", "close"}, "trade_date", start_date, end_date};
    }
    if (dataset == "trading_status") {
        return {{"instrument_id", "trade_date", "status"}, "trade_date", start_date, end_date};
    }
    if (dataset == "price_limits") {
        return {
            {"instrument_id", "trade_date", "upper_limit", "lower_limit"},
            "trade_date", start_date, end_date
        };
    }
    if (dataset == "daily_bars") {
        return {
            {"instrument_id", "asset_type", "trade_date", "open", "high", "low", "close", "volume"},
            "trade_date", start_date, end_date
        };
    }
    if (dataset == "corporate_actions") {
        return {
            {"instrument_id", "effective_date", "cash_per_share", "share_ratio"},
            "effective_date", start_date, end_date
        };
    }
    throw DomainError("UNSUPPORTED_DATASET", "Snapshot contains an unsupported dataset member.");
}

std::shared_ptr<arrow::Table> read_parquet(
    const std::filesystem::path& path, const ParquetSelection& selection
) {
    auto input_result = arrow::io::ReadableFile::Open(path.string());
    if (!input_result.ok()) {
        throw DomainError(
            "PARQUET_OPEN_FAILED", "A snapshot Parquet file could not be opened.", false,
            {{"arrow_status", input_result.status().ToString()}}
        );
    }
    auto reader_result = parquet::arrow::OpenFile(
        *input_result, arrow::default_memory_pool()
    );
    if (!reader_result.ok()) {
        throw DomainError(
            "PARQUET_OPEN_FAILED", "A snapshot Parquet reader could not be created.", false,
            {{"arrow_status", reader_result.status().ToString()}}
        );
    }
    auto reader = std::move(*reader_result);
    const auto metadata = reader->parquet_reader()->metadata();
    const auto* parquet_schema = metadata->schema();
    std::vector<int> column_indices;
    column_indices.reserve(selection.columns.size());
    for (const auto& name : selection.columns) {
        const auto index = parquet_schema->ColumnIndex(name);
        if (index < 0) {
            throw DomainError(
                "DATA_SCHEMA_MISMATCH", "Required Parquet column is missing.", false,
                {{"column", name}}
            );
        }
        column_indices.push_back(index);
    }

    std::vector<int> row_groups;
    row_groups.reserve(metadata->num_row_groups());
    const auto date_index = selection.date_column
        ? parquet_schema->ColumnIndex(*selection.date_column)
        : -1;
    if (selection.date_column && date_index < 0) {
        throw DomainError("DATA_SCHEMA_MISMATCH", "Parquet date column is missing.");
    }
    const auto start_days = days_since_epoch(selection.start_date);
    const auto end_days = days_since_epoch(selection.end_date);
    for (int row_group = 0; row_group < metadata->num_row_groups(); ++row_group) {
        bool overlaps = true;
        if (date_index >= 0) {
            const auto chunk = metadata->RowGroup(row_group)->ColumnChunk(date_index);
            const auto statistics = chunk->statistics();
            if (statistics && statistics->HasMinMax()) {
                const auto date_statistics =
                    std::dynamic_pointer_cast<parquet::Int32Statistics>(statistics);
                if (!date_statistics) {
                    throw DomainError(
                        "DATA_SCHEMA_MISMATCH", "Parquet date statistics are not INT32."
                    );
                }
                overlaps = date_statistics->max() >= start_days
                    && date_statistics->min() <= end_days;
            }
        }
        if (overlaps) {
            row_groups.push_back(row_group);
        }
    }
    if (row_groups.empty()) {
        return nullptr;
    }
    std::shared_ptr<arrow::Table> table;
    const auto read_status = reader->ReadRowGroups(row_groups, column_indices, &table);
    if (!read_status.ok()) {
        throw DomainError(
            "PARQUET_READ_FAILED", "A snapshot Parquet table could not be read.", false,
            {{"arrow_status", read_status.ToString()}}
        );
    }
    auto combined = table->CombineChunks();
    if (!combined.ok()) {
        throw DomainError(
            "PARQUET_READ_FAILED", "Parquet chunks could not be combined.", false,
            {{"arrow_status", combined.status().ToString()}}
        );
    }
    return *combined;
}

template <typename ArrayType>
std::shared_ptr<ArrayType> column(const arrow::Table& table, const std::string& name) {
    const auto field = table.schema()->GetFieldIndex(name);
    if (field < 0 || table.column(field)->num_chunks() != 1) {
        throw DomainError("DATA_SCHEMA_MISMATCH", "Required Parquet column is missing.");
    }
    const auto array = std::dynamic_pointer_cast<ArrayType>(table.column(field)->chunk(0));
    if (!array) {
        throw DomainError("DATA_SCHEMA_MISMATCH", "Parquet column type does not match contract.");
    }
    return array;
}

Price decimal_price(const arrow::Decimal128Array& values, std::int64_t index) {
    if (values.IsNull(index)) {
        throw DomainError("DATA_SCHEMA_MISMATCH", "Required decimal value is null.");
    }
    const auto type = std::static_pointer_cast<arrow::Decimal128Type>(values.type());
    return Price::parse(arrow::Decimal128(values.GetValue(index)).ToString(type->scale()));
}

Rate decimal_rate(const arrow::Decimal128Array& values, std::int64_t index) {
    if (values.IsNull(index)) {
        throw DomainError("DATA_SCHEMA_MISMATCH", "Required decimal value is null.");
    }
    const auto type = std::static_pointer_cast<arrow::Decimal128Type>(values.type());
    return Rate::parse(arrow::Decimal128(values.GetValue(index)).ToString(type->scale()));
}

TradingDate to_basic_date(std::int32_t days_since_epoch) {
    using namespace std::chrono;
    const year_month_day value{sys_days{} + days{days_since_epoch}};
    return static_cast<int>(value.year()) * 10'000
        + static_cast<unsigned>(value.month()) * 100
        + static_cast<unsigned>(value.day());
}

std::vector<std::filesystem::path> member_files(
    const std::filesystem::path& root, const json& member
) {
    const auto manifest_path = safe_path(root, member.at("manifest_relative_path").get<std::string>());
    verify_hash(manifest_path, member.at("manifest_sha256").get<std::string>());
    const auto manifest = json::parse(read_text(manifest_path));
    if (manifest.value("status", "") != "published") {
        throw DomainError("UNPUBLISHED_DATA_VERSION", "Snapshot references unpublished data.");
    }
    if (manifest.value("dataset", "") != member.at("dataset").get<std::string>()
        || manifest.value("data_version", "") != member.at("data_version").get<std::string>()) {
        throw DomainError(
            "SNAPSHOT_MEMBER_MISMATCH", "Snapshot member identity does not match its manifest."
        );
    }
    std::vector<std::filesystem::path> result;
    for (const auto& file : manifest.at("files")) {
        const auto path = safe_path(root, file.at("relative_path").get<std::string>());
        verify_hash(path, file.at("sha256").get<std::string>());
        result.push_back(path);
    }
    return result;
}

bool partition_overlaps(
    const std::filesystem::path& path, TradingDate start_date, TradingDate end_date
) {
    const auto text = path.generic_string();
    const auto year_marker = text.find("/year=");
    const auto month_marker = text.find("/month=", year_marker);
    if (year_marker == std::string::npos || month_marker == std::string::npos) {
        return true;
    }
    try {
        const auto year = std::stoi(text.substr(year_marker + 6, 4));
        const auto month = std::stoi(text.substr(month_marker + 7, 2));
        if (year < 1 || month < 1 || month > 12) {
            throw std::invalid_argument("partition date");
        }
        const auto partition_month = year * 100 + month;
        return partition_month >= start_date / 100 && partition_month <= end_date / 100;
    } catch (const std::exception&) {
        throw DomainError("INVALID_PARTITION_PATH", "Manifest contains an invalid date partition.");
    }
}

std::string digest_hex(const unsigned char* digest, std::size_t length) {
    std::ostringstream output;
    output << std::hex << std::setfill('0');
    for (std::size_t index = 0; index < length; ++index) {
        output << std::setw(2) << static_cast<unsigned int>(digest[index]);
    }
    return output.str();
}

std::string sha256_stream(std::istream& stream) {
    std::array<char, 64 * 1024> buffer{};
#if defined(_WIN32)
    BCRYPT_ALG_HANDLE algorithm = nullptr;
    BCRYPT_HASH_HANDLE hash = nullptr;
    std::vector<unsigned char> hash_object;
    std::vector<unsigned char> digest;
    const auto cleanup = [&]() {
        if (hash != nullptr) {
            BCryptDestroyHash(hash);
        }
        if (algorithm != nullptr) {
            BCryptCloseAlgorithmProvider(algorithm, 0);
        }
    };
    DWORD object_size = 0;
    DWORD digest_size = 0;
    DWORD bytes_written = 0;
    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, nullptr, 0) < 0
        || BCryptGetProperty(
            algorithm, BCRYPT_OBJECT_LENGTH, reinterpret_cast<PUCHAR>(&object_size),
            sizeof(object_size), &bytes_written, 0
        ) < 0
        || BCryptGetProperty(
            algorithm, BCRYPT_HASH_LENGTH, reinterpret_cast<PUCHAR>(&digest_size),
            sizeof(digest_size), &bytes_written, 0
        ) < 0) {
        cleanup();
        throw DomainError("HASH_FAILED", "Unable to initialize Windows SHA-256.");
    }
    hash_object.resize(object_size);
    digest.resize(digest_size);
    if (BCryptCreateHash(
            algorithm, &hash, hash_object.data(), object_size, nullptr, 0, 0
        ) < 0) {
        cleanup();
        throw DomainError("HASH_FAILED", "Unable to create Windows SHA-256 state.");
    }
    while (stream) {
        stream.read(buffer.data(), static_cast<std::streamsize>(buffer.size()));
        if (stream.gcount() > 0
            && BCryptHashData(
                hash, reinterpret_cast<PUCHAR>(buffer.data()),
                static_cast<ULONG>(stream.gcount()), 0
            ) < 0) {
            cleanup();
            throw DomainError("HASH_FAILED", "Unable to update Windows SHA-256.");
        }
    }
    if (BCryptFinishHash(hash, digest.data(), digest_size, 0) < 0) {
        cleanup();
        throw DomainError("HASH_FAILED", "Unable to finalize Windows SHA-256.");
    }
    cleanup();
    return digest_hex(digest.data(), digest.size());
#else
    EVP_MD_CTX* context = EVP_MD_CTX_new();
    if (context == nullptr || EVP_DigestInit_ex(context, EVP_sha256(), nullptr) != 1) {
        EVP_MD_CTX_free(context);
        throw DomainError("HASH_FAILED", "Unable to initialize SHA-256.");
    }
    while (stream) {
        stream.read(buffer.data(), static_cast<std::streamsize>(buffer.size()));
        if (stream.gcount() > 0
            && EVP_DigestUpdate(context, buffer.data(), static_cast<std::size_t>(stream.gcount()))
                != 1) {
            EVP_MD_CTX_free(context);
            throw DomainError("HASH_FAILED", "Unable to update SHA-256.");
        }
    }
    std::array<unsigned char, EVP_MAX_MD_SIZE> digest{};
    unsigned int length = 0;
    if (EVP_DigestFinal_ex(context, digest.data(), &length) != 1) {
        EVP_MD_CTX_free(context);
        throw DomainError("HASH_FAILED", "Unable to finalize SHA-256.");
    }
    EVP_MD_CTX_free(context);
    return digest_hex(digest.data(), length);
#endif
}

}  // namespace

std::string sha256_file(const std::filesystem::path& path) {
    std::ifstream stream(path, std::ios::binary);
    if (!stream) {
        throw DomainError("DATA_FILE_MISSING", "Cannot hash missing data file.");
    }
    return sha256_stream(stream);
}

std::string sha256_text(const std::string& value) {
    std::istringstream stream(value);
    return sha256_stream(stream);
}

ManifestDataPortal::ManifestDataPortal(
    std::filesystem::path data_root, std::string snapshot_id,
    std::vector<std::string> universe, TradingDate start_date, TradingDate end_date
) : root_(std::filesystem::weakly_canonical(std::move(data_root))) {
    const auto snapshot_directory = safe_path(
        root_, "snapshots/snapshot=" + snapshot_id
    );
    const auto snapshot_path = snapshot_directory / "manifest.json";
    const auto hash_path = snapshot_directory / "manifest.sha256";
    const auto expected = read_text(hash_path).substr(0, 64);
    verify_hash(snapshot_path, expected);
    const auto snapshot = json::parse(read_text(snapshot_path));
    if (snapshot.value("data_snapshot_id", "") != snapshot_id
        || snapshot.value("status", "") != "published") {
        throw DomainError("INVALID_DATA_SNAPSHOT", "Snapshot identity or state is invalid.");
    }

    std::map<std::string, AssetType> asset_types;
    std::map<std::pair<TradingDate, std::string>, Price> adjusted;
    std::map<std::pair<TradingDate, std::string>, TradingStatus> statuses;
    std::map<std::pair<TradingDate, std::string>, std::pair<Price, Price>> limits;
    std::set<std::pair<TradingDate, std::string>> keys;
    const std::set<std::string> requested_instruments(universe.begin(), universe.end());
    const auto accepts = [&](const std::string& instrument, TradingDate date) {
        return date >= start_date && date <= end_date
            && (requested_instruments.empty() || requested_instruments.contains(instrument));
    };
    std::set<std::string> member_datasets;
    const std::set<std::string> required_datasets{
        "instruments", "trade_calendar", "daily_bars", "adjusted_daily_bars"
    };
    // Suspension and price-limit datasets are enhancement-only: live providers
    // do not publish them yet, so snapshots without them trade with no
    // suspension/limit constraints instead of being rejected.
    const std::set<std::string> optional_datasets{"trading_status", "price_limits"};

    for (const auto& member : snapshot.at("members")) {
        const auto dataset = member.at("dataset").get<std::string>();
        if (!member_datasets.insert(dataset).second) {
            throw DomainError("DUPLICATE_SNAPSHOT_MEMBER", "Snapshot repeats a dataset member.");
        }
        for (const auto& path : member_files(root_, member)) {
            if (!partition_overlaps(path, start_date, end_date)) {
                continue;
            }
            const auto table = read_parquet(
                path, dataset_selection(dataset, start_date, end_date)
            );
            if (!table) {
                continue;
            }
            if (dataset == "instruments") {
                const auto ids = column<arrow::StringArray>(*table, "instrument_id");
                const auto types = column<arrow::StringArray>(*table, "asset_type");
                for (std::int64_t row = 0; row < table->num_rows(); ++row) {
                    const auto id = ids->GetString(row);
                    if (!requested_instruments.empty() && !requested_instruments.contains(id)) {
                        continue;
                    }
                    const auto type = types->GetString(row);
                    if (type != "equity" && type != "etf") {
                        throw DomainError("DATA_ENUM_INVALID", "Instrument asset type is invalid.");
                    }
                    if (!asset_types.emplace(
                            id, type == "etf" ? AssetType::etf : AssetType::equity
                        ).second) {
                        throw DomainError("DUPLICATE_INSTRUMENT", "Instrument member has duplicate IDs.");
                    }
                }
            } else if (dataset == "trade_calendar") {
                const auto dates = column<arrow::Date32Array>(*table, "trade_date");
                const auto opens = column<arrow::BooleanArray>(*table, "is_open");
                for (std::int64_t row = 0; row < table->num_rows(); ++row) {
                    const auto date = to_basic_date(dates->Value(row));
                    if (opens->Value(row) && date >= start_date && date <= end_date) {
                        dates_.push_back(date);
                    }
                }
            } else if (dataset == "adjusted_daily_bars") {
                const auto ids = column<arrow::StringArray>(*table, "instrument_id");
                const auto dates = column<arrow::Date32Array>(*table, "trade_date");
                const auto closes = column<arrow::Decimal128Array>(*table, "close");
                for (std::int64_t row = 0; row < table->num_rows(); ++row) {
                    const auto date = to_basic_date(dates->Value(row));
                    const auto id = ids->GetString(row);
                    if (!accepts(id, date)) {
                        continue;
                    }
                    const auto close = decimal_price(*closes, row);
                    if (close.raw() <= 0 || !adjusted.emplace(
                            std::pair{date, id}, close
                        ).second) {
                        throw DomainError(
                            "INVALID_ADJUSTED_BAR", "Adjusted bars contain a non-positive or duplicate close."
                        );
                    }
                }
            } else if (dataset == "trading_status") {
                const auto ids = column<arrow::StringArray>(*table, "instrument_id");
                const auto dates = column<arrow::Date32Array>(*table, "trade_date");
                const auto values = column<arrow::StringArray>(*table, "status");
                for (std::int64_t row = 0; row < table->num_rows(); ++row) {
                    const auto date = to_basic_date(dates->Value(row));
                    const auto id = ids->GetString(row);
                    if (!accepts(id, date)) {
                        continue;
                    }
                    const auto value = values->GetString(row);
                    if (value != "trading" && value != "suspended" && value != "unknown") {
                        throw DomainError("DATA_ENUM_INVALID", "Trading status is invalid.");
                    }
                    const auto status = value == "trading" ? TradingStatus::trading
                        : value == "suspended" ? TradingStatus::suspended
                                                 : TradingStatus::unknown;
                    if (!statuses.emplace(
                            std::pair{date, id}, status
                        ).second) {
                        throw DomainError("DUPLICATE_MARKET_KEY", "Duplicate trading-status key.");
                    }
                }
            } else if (dataset == "price_limits") {
                const auto ids = column<arrow::StringArray>(*table, "instrument_id");
                const auto dates = column<arrow::Date32Array>(*table, "trade_date");
                const auto upper = column<arrow::Decimal128Array>(*table, "upper_limit");
                const auto lower = column<arrow::Decimal128Array>(*table, "lower_limit");
                for (std::int64_t row = 0; row < table->num_rows(); ++row) {
                    const auto date = to_basic_date(dates->Value(row));
                    const auto id = ids->GetString(row);
                    if (!accepts(id, date)) {
                        continue;
                    }
                    const auto upper_value = decimal_price(*upper, row);
                    const auto lower_value = decimal_price(*lower, row);
                    if (lower_value.raw() <= 0 || lower_value > upper_value
                        || !limits.emplace(
                            std::pair{date, id},
                            std::pair{upper_value, lower_value}
                        ).second) {
                        throw DomainError(
                            "INVALID_PRICE_LIMIT", "Price limits are invalid or duplicated."
                        );
                    }
                }
            } else if (dataset == "daily_bars") {
                const auto ids = column<arrow::StringArray>(*table, "instrument_id");
                const auto types = column<arrow::StringArray>(*table, "asset_type");
                const auto dates = column<arrow::Date32Array>(*table, "trade_date");
                const auto opens = column<arrow::Decimal128Array>(*table, "open");
                const auto highs = column<arrow::Decimal128Array>(*table, "high");
                const auto lows = column<arrow::Decimal128Array>(*table, "low");
                const auto closes = column<arrow::Decimal128Array>(*table, "close");
                const auto volumes = column<arrow::Int64Array>(*table, "volume");
                for (std::int64_t row = 0; row < table->num_rows(); ++row) {
                    const auto key = std::pair{
                        to_basic_date(dates->Value(row)), ids->GetString(row)
                    };
                    if (!accepts(key.second, key.first)) {
                        continue;
                    }
                    if (!keys.insert(key).second) {
                        throw DomainError("DUPLICATE_MARKET_KEY", "Duplicate daily bar key.");
                    }
                    const auto asset_type = types->GetString(row);
                    if (asset_type != "equity" && asset_type != "etf") {
                        throw DomainError("DATA_ENUM_INVALID", "Daily bar asset type is invalid.");
                    }
                    const auto open = decimal_price(*opens, row);
                    const auto high = decimal_price(*highs, row);
                    const auto low = decimal_price(*lows, row);
                    const auto close = decimal_price(*closes, row);
                    if (open.raw() <= 0 || high.raw() <= 0 || low.raw() <= 0 || close.raw() <= 0
                        || high < std::max(open, close) || low > std::min(open, close)
                        || volumes->Value(row) < 0) {
                        throw DomainError("INVALID_DAILY_BAR", "Daily bar violates OHLC constraints.");
                    }
                    bars_[key] = MarketBar{
                        key.second, key.first,
                        asset_type == "etf" ? AssetType::etf : AssetType::equity,
                        open, high, low, close,
                        Price{}, volumes->Value(row), TradingStatus::unknown,
                        std::nullopt, std::nullopt
                    };
                }
            } else if (dataset == "corporate_actions") {
                const auto ids = column<arrow::StringArray>(*table, "instrument_id");
                const auto dates = column<arrow::Date32Array>(*table, "effective_date");
                const auto cash = column<arrow::Decimal128Array>(*table, "cash_per_share");
                const auto ratio = column<arrow::Decimal128Array>(*table, "share_ratio");
                for (std::int64_t row = 0; row < table->num_rows(); ++row) {
                    const auto date = to_basic_date(dates->Value(row));
                    const auto id = ids->GetString(row);
                    if (!accepts(id, date)) {
                        continue;
                    }
                    CorporateAction action{
                        id, date,
                        std::nullopt, std::nullopt
                    };
                    if (!cash->IsNull(row)) {
                        action.cash_per_share = Money::from_raw(decimal_price(*cash, row).raw());
                    }
                    if (!ratio->IsNull(row)) {
                        action.share_ratio = decimal_rate(*ratio, row);
                    }
                    actions_.emplace(action.effective_date, action);
                }
            }
        }
    }
    if (!std::ranges::includes(member_datasets, required_datasets)) {
        throw DomainError("INCOMPLETE_DATA_SNAPSHOT", "Snapshot is missing a required dataset member.");
    }
    const bool has_status_member = member_datasets.contains("trading_status");
    const bool has_limits_member = member_datasets.contains("price_limits");
    for (auto& [key, bar] : bars_) {
        const auto instrument = asset_types.find(bar.instrument_id);
        if (instrument == asset_types.end() || instrument->second != bar.asset_type) {
            throw DomainError(
                "INSTRUMENT_REFERENCE_MISMATCH", "Daily bar instrument metadata is missing or inconsistent."
            );
        }
        if (!adjusted.contains(key)
            || (has_status_member && !statuses.contains(key))
            || (has_limits_member && !limits.contains(key))) {
            throw DomainError(
                "INCOMPLETE_MARKET_SNAPSHOT", "Bar lacks adjusted price, status, or price limits."
            );
        }
        bar.adjusted_close = adjusted.at(key);
        bar.status = has_status_member ? statuses.at(key) : TradingStatus::trading;
        if (has_limits_member) {
            bar.upper_limit = limits.at(key).first;
            bar.lower_limit = limits.at(key).second;
        }
    }
    std::ranges::sort(dates_);
    dates_.erase(std::unique(dates_.begin(), dates_.end()), dates_.end());
}

std::vector<TradingDate> ManifestDataPortal::trading_dates(
    TradingDate start, TradingDate end
) const {
    std::vector<TradingDate> result;
    std::ranges::copy_if(dates_, std::back_inserter(result), [=](TradingDate value) {
        return value >= start && value <= end;
    });
    return result;
}

std::vector<MarketBar> ManifestDataPortal::bars(TradingDate date) const {
    std::vector<MarketBar> result;
    for (auto iterator = bars_.lower_bound({date, ""});
         iterator != bars_.end() && iterator->first.first == date; ++iterator) {
        result.push_back(iterator->second);
    }
    return result;
}

std::optional<MarketBar> ManifestDataPortal::previous_bar(
    const std::string& instrument_id, TradingDate date
) const {
    std::optional<MarketBar> result;
    for (const auto& [key, bar] : bars_) {
        if (key.first >= date) {
            break;
        }
        if (key.second == instrument_id) {
            result = bar;
        }
    }
    return result;
}

std::vector<CorporateAction> ManifestDataPortal::corporate_actions(TradingDate date) const {
    const auto [begin, end] = actions_.equal_range(date);
    std::vector<CorporateAction> result;
    for (auto iterator = begin; iterator != end; ++iterator) {
        result.push_back(iterator->second);
    }
    return result;
}

}  // namespace quant::core
