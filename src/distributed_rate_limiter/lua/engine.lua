local function now_ms()
  local t = redis.call('TIME')
  return tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
end

local function plan_fixed(key, limit, window, burst, cost, now)
  local wid = math.floor(now / window)
  local h = redis.call('HMGET', key, 'w', 'c')
  local used = tonumber(h[1]) == wid and (tonumber(h[2]) or 0) or 0
  if used + cost > limit then return { ok = false, retry = window - (now % window), rem = 0 } end
  return { ok = true, rem = limit - used - cost, commit = function()
    redis.call('HSET', key, 'w', wid, 'c', used + cost)
    redis.call('PEXPIRE', key, window * 2)
  end }
end

local function plan_sliding(key, limit, window, burst, cost, now)
  local wid = math.floor(now / window)
  local h = redis.call('HMGET', key, 'w', 'c', 'p')
  local w, c, p = tonumber(h[1]), tonumber(h[2]) or 0, tonumber(h[3]) or 0
  if w == wid - 1 then p, c = c, 0 elseif w ~= wid then p, c = 0, 0 end
  local frac = (now % window) / window
  local est = p * (1 - frac) + c
  if est + cost > limit then
    local room = limit - c - cost
    local retry = window - (now % window)
    if p > 0 and room >= 0 then retry = math.max(1, math.ceil(((1 - room / p) - frac) * window)) end
    return { ok = false, retry = retry, rem = 0 }
  end
  return { ok = true, rem = math.max(0, math.floor(limit - est - cost)), commit = function()
    redis.call('HSET', key, 'w', wid, 'c', c + cost, 'p', p)
    redis.call('PEXPIRE', key, window * 2)
  end }
end

local function plan_gcra(key, limit, window, burst, cost, now)
  local interval = window / limit
  local tat = math.max(tonumber(redis.call('GET', key)) or now, now)
  local new_tat = tat + cost * interval
  local allow_at = new_tat - burst * interval
  if now < allow_at then return { ok = false, retry = math.ceil(allow_at - now), rem = 0 } end
  return { ok = true, rem = math.floor((now - allow_at) / interval), commit = function()
    redis.call('SET', key, string.format('%.3f', new_tat), 'PX', math.ceil(new_tat - now) + 1)
  end }
end

local planners = { plan_fixed, plan_sliding, plan_gcra }
local n, now = tonumber(ARGV[1]), tonumber(ARGV[2]) or now_ms()
local plans, allowed, binding, worst = {}, true, 0, 0
for i = 1, n do
  local o = 2 + (i - 1) * 5
  local p = planners[tonumber(ARGV[o + 1])](KEYS[i], tonumber(ARGV[o + 2]), tonumber(ARGV[o + 3]), tonumber(ARGV[o + 4]), tonumber(ARGV[o + 5]), now)
  plans[i] = p
  if not p.ok then
    allowed = false
    if binding == 0 or p.retry > worst then binding, worst = i, p.retry end
  end
end
if allowed then for i = 1, n do plans[i].commit() end end
local out = { allowed and 1 or 0, binding, worst }
for i = 1, n do out[#out + 1] = plans[i].rem end
return out
