import sys, json, contextlib

def run(name, provider):
    import fl
    if provider == 'leofame':
        client = fl.LeofameTik()
    else:
        client = fl.Tik(base=fl.PROVIDERS[provider]['base'], provider=provider)
    try:
        result = client.send_follow(name)
        if result.get('code')=='human_check' or result.get('human_check') is True:
            return ['Cần xác minh truy cập',0,True]
        wake = fl.as_epoch(result.get('retry_at') or result.get('next_at')) or 0
        if fl._classify_body_limit(result)=='cooldown': return ['Dịch vụ yêu cầu chờ',wake,False]
        if fl._classify_body_limit(result)=='daily':
            return ['Đạt giới hạn ngày',wake or fl.next_midnight(),False]
        ok, _ = fl._is_confirmed_delivery(result)
        return ['API đã xác nhận' if ok else 'API chưa xác nhận', wake, False]
    except fl.ApiError as e:
        if e.daily: return ['Đạt giới hạn ngày', e.wake_at or fl.next_midnight(),False]
        if e.cooldown: return ['Dịch vụ yêu cầu chờ',e.wake_at or 0,False]
        if e.not_found: return ['Không tìm thấy ID hoặc hồ sơ riêng tư',0,True]
        if e.human_check: return ['Cần xác minh truy cập',0,True]
        if e.status in (401,403): return [f'Bị từ chối truy cập (HTTP {e.status})',0,True]
        return [f'Lỗi API HTTP {e.status}',e.wake_at or 0,False]
    except Exception as e:
        if any(x in str(e).lower() for x in ('turnstile','human_check','captcha')):
            return ['Cần xác minh truy cập',0,True]
        if '403' in str(e): return ['Bị từ chối truy cập (HTTP 403)',0,True]
        if 'cloudflare' in str(e).lower():
            return ['Dịch vụ yêu cầu xác minh hoặc chặn truy cập',0,True]
        return ['Lỗi kết nối hoặc dịch vụ · '+type(e).__name__,0,False]

if __name__ == '__main__':
    with contextlib.redirect_stdout(sys.stderr):
        result=run(*sys.argv[1:])
    print(json.dumps(result))

