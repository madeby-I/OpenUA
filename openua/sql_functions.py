"""The functions a visitor's SQL may call (see policy_sql): an allowlist, so a function DuckDB adds or one
nobody thought about is refused until it is looked at. Nothing here reads files, settings, the environment,
runs SQL from a string, plans another query or changes state. Add a name only when all of that holds.

One scalar call cannot be interrupted and is not covered by the memory limit, so functions that can make a huge
value from a small number are left out or capped
(range, generate_series, repeat, lpad, rpad in policy_sql.CAP_MACROS; printf and format widths in policy_sql)."""

from __future__ import annotations

_OPERATORS = "!~~ !~~* ~~ ~~* ~~~ !~~~ like_escape ilike_escape not_like_escape not_ilike_escape + - * / // % ** ^ ^@ -> ->> || @> <@ && ~ !~ << >> & | @ !"
_NUMBERS = """abs acos add asin atan atan2 bit_count cbrt ceil ceiling cos cot degrees divide even exp factorial floor
fdiv fmod gamma gcd greatest isfinite isinf isnan lcm least lgamma ln log log10 log2 mod multiply nextafter pi pow
power radians round round_even sign signbit sin sqrt subtract tan trunc xor random"""
_TEXT = """array_to_string ascii bar bit_length char_length character_length chr concat concat_ws contains
damerau_levenshtein ends_with format formatreadabledecimalsize formatreadablesize format_bytes from_base64 hamming
hash hex instr jaccard jaro_similarity jaro_winkler_similarity lcase left left_grapheme len length length_grapheme
levenshtein lower lpad ltrim md5 md5_number mismatches nfc_normalize not_like_escape ord parse_dirname parse_filename
parse_path position prefix printf regexp_escape regexp_extract regexp_extract_all regexp_full_match regexp_matches
regexp_replace regexp_split_to_array regexp_split_to_table repeat replace reverse right right_grapheme rpad rtrim sha1
sha256 split split_part starts_with str_split str_split_regex string_split string_split_regex string_to_array strip_accents
strlen strpos substr substring substring_grapheme suffix  to_base64 to_hex translate trim ucase unicode upper
url_decode url_encode bin unhex unbin base64 encode decode overlay"""
_DATES = """age century current_date current_time current_timestamp date date_add date_diff date_part date_sub date_trunc
current_localtime current_localtimestamp get_current_timestamp localtime localtimestamp
datediff datepart datesub datetrunc day dayname dayofmonth dayofweek dayofyear decade epoch epoch_ms epoch_ns epoch_us
era get_current_time get_current_timestamp hour isodow isoyear julian last_day make_date make_time make_timestamp
make_timestamptz microsecond millennium millisecond minute month monthname now quarter second strftime strptime
time_bucket timezone timezone_hour timezone_minute to_centuries to_days to_decades to_hours to_microseconds
to_millennia to_milliseconds to_minutes to_months to_quarters to_seconds to_timestamp to_weeks to_years today
transaction_timestamp try_strptime week weekday weekofyear year yearweek"""
_JSON = """from_json from_json_strict json json_array json_array_length json_contains json_exists
json_extract json_extract_path json_extract_path_text json_extract_string json_group_array json_group_object
json_group_structure json_keys json_merge_patch json_object json_pretty json_quote json_structure json_transform
json_transform_strict json_type json_valid json_value row_to_json array_to_json to_json"""
_NESTED = """aggregate apply array_aggr array_aggregate array_append array_apply array_cat array_concat array_contains
array_cosine_similarity array_distance array_distinct array_extract array_filter array_has array_has_all array_has_any
array_indexof array_inner_product array_intersect array_length array_position array_push_back array_push_front
array_reduce  array_reverse array_reverse_sort array_slice array_sort array_transform array_unique
array_value array_where array_zip cardinality element_at filter flatten list list_aggr list_aggregate list_any_value
list_append list_apply list_avg list_cat list_concat list_contains list_count list_distinct list_element list_extract
list_filter list_first list_grade_up list_has list_has_all list_has_any list_indexof list_intersect list_last list_max
list_median list_min list_mode list_pack list_position list_prepend list_reduce  list_reverse
list_reverse_sort list_select list_slice list_sort list_string_agg list_sum list_transform list_unique list_value
list_where list_zip map map_concat map_contains map_entries map_extract map_extract_value map_from_entries map_keys
map_values   row struct_concat struct_extract struct_insert struct_pack struct_update union_extract
range generate_series union_tag union_value unnest unpivot_list coalesce nullif ifnull if constant_or_null typeof pg_typeof error_on_null
alias equi_width_bins"""
_AGGREGATES = """any_value approx_count_distinct approx_quantile approx_top_k arg_max arg_max_null arg_min arg_min_null
argmax argmin array_agg avg bit_and bit_or bit_xor bool_and bool_or corr count count_if count_star countif covar_pop
covar_samp entropy favg first fsum geomean geometric_mean group_concat histogram histogram_exact kahan_sum kurtosis
kurtosis_pop last listagg mad max max_by mean median min min_by mode product quantile quantile_cont quantile_disc
regr_avgx regr_avgy regr_count regr_intercept regr_r2 regr_slope regr_sxx regr_sxy regr_syy reservoir_quantile sem
skewness stddev stddev_pop stddev_samp string_agg sum sum_no_overflow sumkahan var_pop var_samp variance wavg
weighted_avg"""
_WINDOW = "cume_dist dense_rank first_value lag last_value lead nth_value ntile percent_rank rank rank_dense row_number fill"

ALLOWED_FUNCTIONS = frozenset(
    " ".join((_OPERATORS, _NUMBERS, _TEXT, _DATES, _JSON, _NESTED, _AGGREGATES, _WINDOW)).split()
)
