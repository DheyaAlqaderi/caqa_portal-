from django import template

register = template.Library()

@register.filter(name='dict_get')
def dict_get(dictionary, key):
    if not dictionary or not isinstance(dictionary, dict):
        return None
    return dictionary.get(key)

@register.filter(name='get_item')
def get_item(dictionary, key):
    if not dictionary or not isinstance(dictionary, dict):
        return None
    return dictionary.get(key)

@register.filter(name='permission_actions')
def permission_actions(codename):
    """
    Returns the standard allowed action categories for a given permission codename.
    Actions: View, Add, Edit, Delete, Approve, Export, Manage.
    """
    if not codename:
        return []
    actions = []
    code = codename.lower()
    if 'view' in code or 'monitor' in code:
        actions.append(('عرض', 'secondary', 'fa-eye'))
    if any(k in code for k in ['submit', 'create', 'nominate', 'declare', 'record']):
        actions.append(('إضافة', 'success', 'fa-plus'))
    if any(k in code for k in ['edit', 'draft', 'respond', 'change']):
        actions.append(('تعديل', 'primary', 'fa-pen'))
    if any(k in code for k in ['approve', 'finalize', 'ratify', 'sign', 'decide', 'verify']):
        actions.append(('اعتماد', 'warning', 'fa-stamp'))
    if any(k in code for k in ['manage', 'schedule', 'settings', 'toggle']):
        actions.append(('إدارة', 'dark', 'fa-gear'))
    if any(k in code for k in ['generate', 'comparison', 'registry', 'report']):
        actions.append(('تصدير', 'info', 'fa-file-export'))
    if any(k in code for k in ['delete', 'revoke', 'reject']):
        actions.append(('حذف/حجب', 'danger', 'fa-trash'))

    if not actions:
        actions.append(('إجراء نظام', 'secondary', 'fa-check'))
    return actions


@register.filter(name='has_perm')
def has_perm(user, perm_codename):
    """
    Evaluates whether the user has the specified dynamic permission codename.
    Superusers bypass role-based checks.
    For all authenticated users (including ADMIN), evaluates dynamically through has_permission.
    """
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if getattr(user, 'is_superuser', False):
        return True
    from apps.accounts.permissions import has_permission
    return has_permission(user, perm_codename)

