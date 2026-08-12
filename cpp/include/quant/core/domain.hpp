#pragma once

#include "quant/core/fixed.hpp"

#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <vector>

namespace quant::core {

using TradingDate = std::int32_t;  // ISO basic date YYYYMMDD.
using Quantity = std::int64_t;

enum class AssetType { equity, etf };
enum class Side { buy, sell };
enum class OrderStatus { pending, filled, partially_filled, cancelled, rejected };
enum class TradingStatus { trading, suspended, unknown };

struct MarketBar {
    std::string instrument_id;
    TradingDate trade_date{};
    AssetType asset_type{AssetType::equity};
    Price open{};
    Price high{};
    Price low{};
    Price close{};
    Price adjusted_close{};
    Quantity volume{};
    TradingStatus status{TradingStatus::unknown};
    std::optional<Price> upper_limit;
    std::optional<Price> lower_limit;
};

struct CorporateAction {
    std::string instrument_id;
    TradingDate effective_date{};
    std::optional<Money> cash_per_share;
    std::optional<Rate> share_ratio;
};

struct TargetPosition {
    std::string instrument_id;
    Weight weight{};
};

struct TargetPortfolio {
    std::vector<TargetPosition> positions;
};

struct Order {
    std::string order_id;
    std::string instrument_id;
    Side side{Side::buy};
    Quantity quantity{};
    Quantity filled_quantity{};
    TradingDate created_date{};
    OrderStatus status{OrderStatus::pending};
    std::optional<std::string> terminal_code;
};

struct Fill {
    std::string order_id;
    std::string instrument_id;
    Side side{Side::buy};
    Quantity quantity{};
    Price price{};
    Money notional{};
    Money commission{};
    Money stamp_tax{};
    Money transfer_fee{};
    TradingDate trade_date{};
};

struct Rejection {
    std::string order_id;
    std::string code;
    TradingDate trade_date{};
};

struct Position {
    Quantity total{};
    Quantity sellable{};
    Quantity acquired_today{};
};

struct AccountSnapshot {
    TradingDate trade_date{};
    Money cash{};
    Money market_value{};
    Money total_equity{};
    std::map<std::string, Position> positions;
};

struct LedgerEntry {
    std::string entry_id;
    TradingDate trade_date{};
    std::string instrument_id;
    std::string code;
    Money cash_delta{};
    Quantity quantity_delta{};
};

struct TargetPortfolioSnapshot {
    TradingDate trade_date{};
    TargetPortfolio target;
};

struct JournalEvent {
    std::uint64_t sequence{};
    TradingDate trade_date{};
    std::string code;
    std::string reference;
};

struct FeeSchedule {
    Rate commission_rate{Rate::parse("0.0003000000")};
    Money minimum_commission{Money::parse("5.0000")};
    Rate equity_sell_stamp_rate{Rate::parse("0.0005000000")};
    Rate equity_transfer_rate{Rate::parse("0.0000100000")};
    std::string version{"cn-2024-v1"};
};

struct ExecutionRules {
    Quantity buy_lot_size{100};
    bool buy_t_plus_one{true};
    Price tick_size{Price::parse("0.0001")};
    std::string version{"cn-2024-v1"};
};

struct BacktestRequest {
    std::string request_schema_version{"1.1"};
    std::string data_snapshot_id;
    std::vector<std::string> universe;
    TradingDate start_date{};
    TradingDate end_date{};
    Money initial_cash{};
    std::map<std::string, Position> initial_positions;
    Rate max_participation_rate{Rate::parse("0.1000000000")};
    Rate buy_slippage{Rate::parse("0.0000000000")};
    Rate sell_slippage{Rate::parse("0.0000000000")};
    std::uint64_t random_seed{};
    FeeSchedule fees{};
    ExecutionRules rules{};
};

struct PerformanceMetrics {
    Rate cumulative_return{};
    Rate annualized_return{};
    Rate maximum_drawdown{};
    Rate annualized_volatility{};
    Rate sharpe{};
    Rate turnover{};
    Money total_fees{};
    Rate rejection_rate{};
};

struct BacktestResult {
    std::string experiment_id;
    std::string deterministic_result_hash;
    PerformanceMetrics metrics;
    std::vector<AccountSnapshot> daily_accounts;
    std::vector<TargetPortfolioSnapshot> target_portfolios;
    std::vector<Order> orders;
    std::vector<Fill> fills;
    std::vector<Rejection> rejections;
    std::vector<LedgerEntry> ledger_entries;
    std::vector<JournalEvent> journal;
};

}  // namespace quant::core
