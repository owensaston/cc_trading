#include "quant/core/application.hpp"

#include "quant/core/artifacts.hpp"
#include "quant/core/data_portal.hpp"
#include "quant/core/engine.hpp"
#include "quant/core/version.hpp"

#include <nlohmann/json.hpp>

#include <algorithm>
#include <chrono>
#include <fstream>
#include <set>
#include <sstream>

namespace quant::core {
namespace {

using json = nlohmann::json;

TradingDate parse_date(const std::string& value) {
    if (value.size() != 10 || value[4] != '-' || value[7] != '-') {
        throw DomainError("INVALID_DATE", "Trading date must use YYYY-MM-DD.");
    }
    const auto digits_only = [](std::string_view part) {
        return std::ranges::all_of(part, [](char character) {
            return character >= '0' && character <= '9';
        });
    };
    if (!digits_only(std::string_view(value).substr(0, 4))
        || !digits_only(std::string_view(value).substr(5, 2))
        || !digits_only(std::string_view(value).substr(8, 2))) {
        throw DomainError("INVALID_DATE", "Trading date must use YYYY-MM-DD.");
    }
    const int year = std::stoi(value.substr(0, 4));
    const unsigned month = static_cast<unsigned>(std::stoi(value.substr(5, 2)));
    const unsigned day = static_cast<unsigned>(std::stoi(value.substr(8, 2)));
    if (!std::chrono::year_month_day{
            std::chrono::year{year}, std::chrono::month{month}, std::chrono::day{day}
        }.ok()) {
        throw DomainError("INVALID_DATE", "Trading date is not a valid calendar date.");
    }
    return year * 10'000 + static_cast<int>(month) * 100 + static_cast<int>(day);
}

void write_json(const std::filesystem::path& path, const json& value) {
    std::ofstream stream(path, std::ios::binary | std::ios::trunc);
    if (!stream) {
        throw DomainError("ARTIFACT_WRITE_FAILED", "Unable to write experiment artifact.");
    }
    stream << value.dump();
}

void write_text(const std::filesystem::path& path, const std::string& value) {
    std::ofstream stream(path, std::ios::binary | std::ios::trunc);
    if (!stream) {
        throw DomainError("ARTIFACT_WRITE_FAILED", "Unable to write experiment artifact.");
    }
    stream << value;
}

std::string read_text(const std::filesystem::path& path) {
    std::ifstream stream(path, std::ios::binary);
    if (!stream) {
        throw DomainError("ARTIFACT_FILE_MISSING", "Experiment artifact is missing.");
    }
    return {std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>()};
}

json metrics_json(const PerformanceMetrics& value) {
    return {
        {"cumulative_return", value.cumulative_return.to_string()},
        {"annualized_return", value.annualized_return.to_string()},
        {"maximum_drawdown", value.maximum_drawdown.to_string()},
        {"annualized_volatility", value.annualized_volatility.to_string()},
        {"sharpe", value.sharpe.to_string()},
        {"turnover", value.turnover.to_string()},
        {"total_fees", value.total_fees.to_string()},
        {"rejection_rate", value.rejection_rate.to_string()},
    };
}

std::string order_status_text(OrderStatus status) {
    switch (status) {
    case OrderStatus::pending: return "pending";
    case OrderStatus::filled: return "filled";
    case OrderStatus::partially_filled: return "partially_filled";
    case OrderStatus::cancelled: return "cancelled";
    case OrderStatus::rejected: return "rejected";
    }
    throw DomainError("INVALID_ORDER_STATUS", "Order status cannot be serialized.");
}

json result_json(const BacktestResult& result) {
    json accounts = json::array();
    for (const auto& account : result.daily_accounts) {
        json positions = json::object();
        for (const auto& [instrument, position] : account.positions) {
            positions[instrument] = {
                {"total", position.total},
                {"sellable", position.sellable},
                {"acquired_today", position.acquired_today},
            };
        }
        accounts.push_back({
            {"trade_date", account.trade_date},
            {"cash", account.cash.to_string()},
            {"market_value", account.market_value.to_string()},
            {"total_equity", account.total_equity.to_string()},
            {"positions", positions},
        });
    }
    json orders = json::array();
    for (const auto& order : result.orders) {
        orders.push_back({
            {"order_id", order.order_id},
            {"instrument_id", order.instrument_id},
            {"side", order.side == Side::buy ? "buy" : "sell"},
            {"quantity", order.quantity},
            {"filled_quantity", order.filled_quantity},
            {"created_date", order.created_date},
            {"status", order_status_text(order.status)},
            {"terminal_code", order.terminal_code ? json(*order.terminal_code) : json(nullptr)},
        });
    }
    json fills = json::array();
    for (const auto& fill : result.fills) {
        fills.push_back({
            {"order_id", fill.order_id},
            {"instrument_id", fill.instrument_id},
            {"side", fill.side == Side::buy ? "buy" : "sell"},
            {"quantity", fill.quantity},
            {"price", fill.price.to_string()},
            {"notional", fill.notional.to_string()},
            {"commission", fill.commission.to_string()},
            {"stamp_tax", fill.stamp_tax.to_string()},
            {"transfer_fee", fill.transfer_fee.to_string()},
            {"trade_date", fill.trade_date},
        });
    }
    json rejections = json::array();
    for (const auto& rejection : result.rejections) {
        rejections.push_back({
            {"order_id", rejection.order_id},
            {"code", rejection.code},
            {"trade_date", rejection.trade_date},
        });
    }
    json targets = json::array();
    for (const auto& snapshot : result.target_portfolios) {
        json positions = json::array();
        for (const auto& position : snapshot.target.positions) {
            positions.push_back({
                {"instrument_id", position.instrument_id},
                {"weight", position.weight.to_string()},
            });
        }
        targets.push_back({{"trade_date", snapshot.trade_date}, {"positions", positions}});
    }
    json ledger = json::array();
    for (const auto& entry : result.ledger_entries) {
        ledger.push_back({
            {"entry_id", entry.entry_id},
            {"trade_date", entry.trade_date},
            {"instrument_id", entry.instrument_id},
            {"code", entry.code},
            {"cash_delta", entry.cash_delta.to_string()},
            {"quantity_delta", entry.quantity_delta},
        });
    }
    json journal = json::array();
    for (const auto& event : result.journal) {
        journal.push_back({
            {"sequence", event.sequence},
            {"trade_date", event.trade_date},
            {"code", event.code},
            {"reference", event.reference},
        });
    }
    return {
        {"metrics", metrics_json(result.metrics)},
        {"daily_accounts", accounts},
        {"target_portfolios", targets},
        {"orders", orders},
        {"fills", fills},
        {"rejections", rejections},
        {"ledger", ledger},
        {"journal", journal},
    };
}

BacktestRequest parse_request(const json& value) {
    if (!value.is_object()) {
        throw DomainError("INVALID_BACKTEST_REQUEST", "BacktestRequest must be a JSON object.");
    }
    static const std::set<std::string> allowed_fields{
        "request_schema_version", "data_snapshot_id", "strategy_snapshot", "universe",
        "start_date", "end_date", "execution_rule_version", "fee_version", "slippage",
        "max_participation_rate", "risk_config", "initial_cash", "initial_positions",
        "random_seed"
    };
    for (const auto& [name, ignored] : value.items()) {
        static_cast<void>(ignored);
        if (!allowed_fields.contains(name)) {
            throw DomainError(
                "INVALID_BACKTEST_REQUEST", "BacktestRequest contains an unknown field.", false,
                {{"field", name}}
            );
        }
    }
    if (value.value("request_schema_version", "") != "1.1") {
        throw DomainError("INVALID_BACKTEST_REQUEST", "BacktestRequest must use schema 1.1.");
    }
    if (!value.contains("strategy_snapshot") || !value.at("strategy_snapshot").is_object()
        || !value.at("strategy_snapshot").contains("name")
        || !value.at("strategy_snapshot").contains("version")
        || !value.contains("risk_config") || !value.at("risk_config").is_object()) {
        throw DomainError(
            "INVALID_BACKTEST_REQUEST",
            "Strategy snapshot must identify name/version and risk config must be an object."
        );
    }
    BacktestRequest request;
    request.request_schema_version = "1.1";
    request.data_snapshot_id = value.at("data_snapshot_id").get<std::string>();
    if (request.data_snapshot_id.empty()) {
        throw DomainError("INVALID_BACKTEST_REQUEST", "data_snapshot_id cannot be empty.");
    }
    const auto& universe = value.at("universe");
    if (!universe.is_array() || universe.empty()) {
        throw DomainError("INVALID_BACKTEST_REQUEST", "Universe must contain an instrument.");
    }
    std::set<std::string> unique_instruments;
    for (const auto& item : universe) {
        const auto instrument = item.get<std::string>();
        if (instrument.empty() || !unique_instruments.insert(instrument).second) {
            throw DomainError(
                "INVALID_BACKTEST_REQUEST", "Universe instruments must be non-empty and unique."
            );
        }
        request.universe.push_back(instrument);
    }
    request.start_date = parse_date(value.at("start_date").get<std::string>());
    request.end_date = parse_date(value.at("end_date").get<std::string>());
    if (request.start_date > request.end_date) {
        throw DomainError("INVALID_BACKTEST_REQUEST", "start_date must be <= end_date.");
    }
    request.initial_cash = Money::parse(value.at("initial_cash").get<std::string>());
    if (request.initial_cash.raw() <= 0) {
        throw DomainError("INVALID_BACKTEST_REQUEST", "initial_cash must be positive.");
    }
    if (value.contains("initial_positions")) {
        const auto& positions = value.at("initial_positions");
        if (!positions.is_object()) {
            throw DomainError("INVALID_BACKTEST_REQUEST", "initial_positions must be an object.");
        }
        for (const auto& [instrument, encoded] : positions.items()) {
            if (instrument.empty() || !encoded.is_object()
                || !encoded.contains("total") || !encoded.contains("sellable")) {
                throw DomainError("INVALID_BACKTEST_REQUEST", "Initial position is incomplete.");
            }
            Position position{};
            position.total = encoded.at("total").get<Quantity>();
            position.sellable = encoded.at("sellable").get<Quantity>();
            position.acquired_today = encoded.value("acquired_today", Quantity{0});
            if (position.total < 0 || position.sellable < 0 || position.acquired_today < 0
                || position.sellable > position.total || position.acquired_today > position.total) {
                throw DomainError("INVALID_INITIAL_POSITION", "Initial position state is invalid.");
            }
            request.initial_positions.emplace(instrument, position);
        }
    }
    request.max_participation_rate = Rate::parse(
        value.at("max_participation_rate").get<std::string>()
    );
    constexpr auto one = 10'000'000'000LL;
    if (request.max_participation_rate.raw() <= 0
        || request.max_participation_rate.raw() > one) {
        throw DomainError(
            "INVALID_BACKTEST_REQUEST", "max_participation_rate must be in (0, 1]."
        );
    }
    const auto& slippage = value.at("slippage");
    if (!slippage.is_object() || !slippage.contains("buy") || !slippage.contains("sell")) {
        throw DomainError("INVALID_BACKTEST_REQUEST", "Slippage must define buy and sell rates.");
    }
    request.buy_slippage = Rate::parse(slippage.at("buy").get<std::string>());
    request.sell_slippage = Rate::parse(slippage.at("sell").get<std::string>());
    if (request.buy_slippage.raw() < 0 || request.buy_slippage.raw() >= one
        || request.sell_slippage.raw() < 0 || request.sell_slippage.raw() >= one) {
        throw DomainError("INVALID_BACKTEST_REQUEST", "Slippage rates must be in [0, 1).");
    }
    request.random_seed = value.at("random_seed").get<std::uint64_t>();
    request.rules.version = value.at("execution_rule_version").get<std::string>();
    request.fees.version = value.at("fee_version").get<std::string>();
    if (request.rules.version != "cn-2024-v1" || request.fees.version != "cn-2024-v1") {
        throw DomainError(
            "UNSUPPORTED_RULE_VERSION", "Requested execution or fee version is not installed.",
            false,
            {{"execution_rule_version", request.rules.version}, {"fee_version", request.fees.version}}
        );
    }
    return request;
}

}  // namespace

std::string run_backtest_json(
    const std::string& request_text, const std::filesystem::path& data_root,
    const std::filesystem::path& artifact_root
) {
    return run_backtest_json(request_text, data_root, artifact_root, nullptr, nullptr);
}

std::string run_backtest_json(
    const std::string& request_text, const std::filesystem::path& data_root,
    const std::filesystem::path& artifact_root, IStrategy* supplied_strategy
) {
    return run_backtest_json(request_text, data_root, artifact_root, supplied_strategy, nullptr);
}

std::string run_backtest_json(
    const std::string& request_text, const std::filesystem::path& data_root,
    const std::filesystem::path& artifact_root, IStrategy* supplied_strategy,
    IProgressObserver* progress_observer
) {
    json request_value;
    BacktestRequest request;
    try {
        request_value = json::parse(request_text);
        request = parse_request(request_value);
    } catch (const DomainError&) {
        throw;
    } catch (const json::exception& error) {
        throw DomainError(
            "INVALID_BACKTEST_REQUEST", "BacktestRequest JSON does not match schema 1.1.",
            false, {{"json_error", error.what()}}
        );
    }
    const auto& instrument = request.universe.front();
    if (supplied_strategy == nullptr
        && request_value.at("strategy_snapshot").at("name").get<std::string>() != "sma_20_60") {
        throw DomainError(
            "UNSUPPORTED_STRATEGY", "CLI supports only the built-in sma_20_60 strategy."
        );
    }
    ManifestDataPortal portal(
        data_root, request.data_snapshot_id, request.universe, request.start_date, request.end_date
    );
    SmaTrendStrategy built_in_strategy(instrument);
    auto& strategy = supplied_strategy == nullptr ? static_cast<IStrategy&>(built_in_strategy)
                                                  : *supplied_strategy;
    BasicRiskManager risk;
    DailyMatcher matcher;
    PerformanceAnalyzer performance;
    BacktestApplicationService application(
        portal, strategy, risk, matcher, performance, progress_observer
    );
    auto result = application.run(request);
    auto domain_result = result_json(result);
    const auto deterministic_hash = sha256_text(json({
        {"request", request_value},
        {"data_snapshot_id", request.data_snapshot_id},
        {"execution_rule_version", request.rules.version},
        {"fee_version", request.fees.version},
        {"domain_result", domain_result},
    }).dump());
    const auto experiment_id = "exp-" + deterministic_hash.substr(0, 24);
    result.deterministic_result_hash = deterministic_hash;
    result.experiment_id = experiment_id;

    const auto staging = artifact_root / "staging" / experiment_id;
    const auto final = artifact_root / "experiments" / experiment_id;
    if (!std::filesystem::exists(final)) {
        std::filesystem::create_directories(staging);
        write_json(staging / "request.json", request_value);
        write_json(staging / "metrics.json", metrics_json(result.metrics));
        write_json(staging / "results.json", domain_result);
        std::ostringstream logs;
        for (const auto& event : result.journal) {
            logs << json({
                {"sequence", event.sequence},
                {"trade_date", event.trade_date},
                {"code", event.code},
                {"reference", event.reference},
            }).dump() << '\n';
        }
        write_text(staging / "logs.jsonl", logs.str());
        json files = json::array();
        for (const auto& name : {"request.json", "metrics.json", "results.json"}) {
            files.push_back({{"relative_path", name}, {"sha256", sha256_file(staging / name)}});
        }
        files.push_back({
            {"relative_path", "logs.jsonl"},
            {"sha256", sha256_file(staging / "logs.jsonl")},
            {"row_count", result.journal.size()},
        });
        for (const auto& artifact : write_result_parquet(staging, result)) {
            files.push_back({
                {"relative_path", artifact.relative_path},
                {"sha256", sha256_file(staging / artifact.relative_path)},
                {"row_count", artifact.row_count},
            });
        }
        const json manifest = {
            {"experiment_manifest_version", "1.1"},
            {"experiment_id", experiment_id},
            {"deterministic_result_hash", deterministic_hash},
            {"engine_version", version()},
            {"data_snapshot_id", request.data_snapshot_id},
            {"execution_rule_version", request.rules.version},
            {"fee_version", request.fees.version},
            {"files", files},
        };
        write_json(staging / "manifest.json", manifest);
        write_text(
            staging / "manifest.sha256",
            sha256_file(staging / "manifest.json") + "  manifest.json\n"
        );
        std::filesystem::create_directories(final.parent_path());
        std::filesystem::rename(staging, final);
    }
    const auto verification = json::parse(verify_experiment_json(artifact_root, experiment_id));
    if (!verification.value("valid", false)) {
        throw DomainError(
            "ARTIFACT_INTEGRITY_FAILED", "Existing experiment artifact failed verification.",
            false, {{"experiment_id", experiment_id}}
        );
    }
    return json({
        {"experiment_id", experiment_id},
        {"deterministic_result_hash", deterministic_hash},
        {"metrics", metrics_json(result.metrics)},
        {"artifact_directory", final.generic_string()},
    }).dump();
}

std::string verify_experiment_json(
    const std::filesystem::path& artifact_root, const std::string& experiment_id
) {
    if (experiment_id.size() != 28 || !experiment_id.starts_with("exp-")
        || !std::ranges::all_of(experiment_id.substr(4), [](char character) {
            return (character >= '0' && character <= '9')
                || (character >= 'a' && character <= 'f');
        })) {
        throw DomainError("INVALID_EXPERIMENT_ID", "Experiment ID has an invalid format.");
    }
    const auto directory = artifact_root / "experiments" / experiment_id;
    const auto manifest_path = directory / "manifest.json";
    json errors = json::array();
    const auto manifest_hash_path = directory / "manifest.sha256";
    if (!std::filesystem::is_regular_file(manifest_path)
        || !std::filesystem::is_regular_file(manifest_hash_path)) {
        return json({
            {"experiment_id", experiment_id},
            {"valid", false},
            {"errors", json::array({"missing:manifest"})},
        }).dump();
    }
    const auto expected_manifest_hash = read_text(manifest_hash_path).substr(0, 64);
    if (sha256_file(manifest_path) != expected_manifest_hash) {
        errors.push_back("hash:manifest.json");
    }
    const auto manifest = json::parse(read_text(manifest_path));
    if (manifest.value("experiment_id", "") != experiment_id) {
        errors.push_back("identity:experiment_id");
    }
    const std::set<std::string> required_files{
        "request.json", "metrics.json", "results.json", "logs.jsonl", "daily_assets.parquet",
        "positions.parquet", "target_portfolios.parquet", "orders.parquet", "fills.parquet",
        "rejections.parquet", "ledger.parquet", "journal.parquet"
    };
    std::set<std::string> actual_files;
    for (const auto& file : manifest.at("files")) {
        const auto relative = file.at("relative_path").get<std::string>();
        const std::filesystem::path relative_path(relative);
        if (relative_path.is_absolute()
            || std::ranges::any_of(relative_path, [](const auto& part) { return part == ".."; })) {
            errors.push_back("unsafe:" + relative);
            continue;
        }
        actual_files.insert(relative);
        const auto path = directory / relative_path;
        if (!std::filesystem::is_regular_file(path)) {
            errors.push_back("missing:" + relative);
        } else if (sha256_file(path) != file.at("sha256").get<std::string>()) {
            errors.push_back("hash:" + relative);
        } else if (file.contains("row_count")) {
            std::int64_t actual_rows = 0;
            if (relative_path.extension() == ".parquet") {
                actual_rows = parquet_row_count(path);
            } else {
                std::ifstream lines(path);
                std::string line;
                while (std::getline(lines, line)) {
                    ++actual_rows;
                }
            }
            if (actual_rows != file.at("row_count").get<std::int64_t>()) {
                errors.push_back("rows:" + relative);
            }
        }
    }
    if (actual_files != required_files) {
        errors.push_back("files:unexpected_set");
    }
    if (errors.empty()) {
        const auto request = json::parse(read_text(directory / "request.json"));
        const auto results = json::parse(read_text(directory / "results.json"));
        const auto recomputed = sha256_text(json({
            {"request", request},
            {"data_snapshot_id", manifest.at("data_snapshot_id")},
            {"execution_rule_version", manifest.at("execution_rule_version")},
            {"fee_version", manifest.at("fee_version")},
            {"domain_result", results},
        }).dump());
        if (manifest.value("deterministic_result_hash", "") != recomputed
            || experiment_id != "exp-" + recomputed.substr(0, 24)) {
            errors.push_back("hash:deterministic_result");
        }
    }
    return json({{"experiment_id", experiment_id}, {"valid", errors.empty()}, {"errors", errors}})
        .dump();
}

}  // namespace quant::core
